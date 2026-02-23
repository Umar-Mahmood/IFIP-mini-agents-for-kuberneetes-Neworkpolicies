"""Agent 3 — Verifier: kubectl dry-run + runtime connectivity tests."""

from __future__ import annotations
import subprocess
import tempfile
import time
import yaml

from policy_agent.config import (
    TEST_NAMESPACE,
    TEST_NAMESPACE_CLIENT,
    POD_READY_TIMEOUT,
    CONNECTIVITY_TIMEOUT,
)
from policy_agent.models import ConnectivityTest, VerifierReport


# ── helpers ──────────────────────────────────────────────────────────────────

def _run(cmd: list[str], timeout: int = 30) -> tuple[int, str, str]:
    """Run a subprocess and return (returncode, stdout, stderr)."""
    result = subprocess.run(
        cmd, capture_output=True, text=True, timeout=timeout
    )
    return result.returncode, result.stdout, result.stderr


def _kubectl(*args: str, timeout: int = 30) -> tuple[int, str, str]:
    return _run(["kubectl", *args], timeout=timeout)


# ── namespace & pod management ────────────────────────────────────────────────

def _ensure_namespace(ns: str) -> None:
    rc, _, _ = _kubectl("get", "namespace", ns)
    if rc != 0:
        _kubectl("create", "namespace", ns)


def _wait_pod_ready(ns: str, name: str, timeout: int = POD_READY_TIMEOUT) -> bool:
    rc, _, _ = _kubectl(
        "wait", "--for=condition=Ready",
        f"pod/{name}", f"-n={ns}",
        f"--timeout={timeout}s",
        timeout=timeout + 5,
    )
    return rc == 0


def _delete_pod(ns: str, name: str) -> None:
    _kubectl("delete", "pod", name, f"-n={ns}", "--ignore-not-found=true",
             "--grace-period=0", "--force")


def _get_pod_ip(ns: str, name: str) -> str:
    _, out, _ = _kubectl(
        "get", "pod", name, f"-n={ns}",
        "-o=jsonpath={.status.podIP}"
    )
    return out.strip()


# ── syntax / dry-run validation ───────────────────────────────────────────────

def _dry_run(yaml_text: str) -> tuple[bool, str]:
    """Apply the policy with --dry-run=server. Returns (passed, error_msg).
    Auto-creates the target namespace if missing so dry-run can proceed."""
    # Ensure namespace exists before server dry-run
    try:
        doc = yaml.safe_load(yaml_text)
        ns = doc.get("metadata", {}).get("namespace", "")
        if ns:
            _ensure_namespace(ns)
    except Exception:
        pass

    with tempfile.NamedTemporaryFile(suffix=".yaml", mode="w", delete=False) as f:
        f.write(yaml_text)
        fname = f.name

    rc, out, err = _kubectl(
        "apply", "--dry-run=server", "-f", fname, timeout=20
    )
    if rc == 0:
        return True, ""
    return False, (err or out).strip()


# ── connectivity test helpers ─────────────────────────────────────────────────

def _can_connect(client_ns: str, client_pod: str,
                 target_ip: str, port: int) -> bool:
    """Return True if the client pod can TCP-connect to target_ip:port."""
    rc, _, _ = _kubectl(
        "exec", client_pod, f"-n={client_ns}", "--",
        "sh", "-c",
        f"nc -zw {CONNECTIVITY_TIMEOUT} {target_ip} {port}",
        timeout=CONNECTIVITY_TIMEOUT + 10,
    )
    return rc == 0


# ── parse policy for test derivation ─────────────────────────────────────────

def _extract_policy_info(yaml_text: str) -> dict:
    """Extract key fields from the NetworkPolicy for test generation."""
    try:
        doc = yaml.safe_load(yaml_text)
        spec = doc.get("spec", {})
        meta = doc.get("metadata", {})
        return {
            "namespace":    meta.get("namespace", "default"),
            "name":         meta.get("name", "policy"),
            "pod_selector": spec.get("podSelector", {}),
            "policy_types": spec.get("policyTypes", []),
            "ingress":      spec.get("ingress", []),
            "egress":       spec.get("egress", []),
        }
    except Exception:
        return {}


def _extract_labels(selector: dict) -> dict:
    """Return matchLabels dict from a selector, or {} for catch-all."""
    return selector.get("matchLabels", {})


def _is_allow_all_except(egress_rules: list) -> bool:
    """Return True if the egress rules are 'allow 0.0.0.0/0 except [CIDRs]'."""
    for rule in egress_rules:
        for to in rule.get("to", []):
            if "ipBlock" in to:
                cidr    = to["ipBlock"].get("cidr", "")
                excepts = to["ipBlock"].get("except", [])
                if cidr == "0.0.0.0/0" and excepts:
                    return True
    return False


def _derive_test_cases(info: dict) -> tuple[dict, dict, list[ConnectivityTest], str]:
    """
    Derive server labels, client labels, expected test cases, and topology.

    Returns (server_labels, client_labels, tests, topology)
    topology: "ingress" → server in policy_ns, clients in policy_ns
              "egress"  → server in netpol-client ns, client in policy_ns
    """
    policy_types  = info.get("policy_types", [])
    ingress_rules = info.get("ingress", [])
    egress_rules  = info.get("egress", [])

    # ── INGRESS policies ──────────────────────────────────────────────────────
    if "Ingress" in policy_types:
        server_labels = _extract_labels(info.get("pod_selector", {})) or {"app": "server"}
        client_labels: dict = {"app": "allowed-client"}

        # Extract client labels from first ingress.from.podSelector if present
        if ingress_rules:
            for f in ingress_rules[0].get("from", []):
                if "podSelector" in f:
                    ml = f["podSelector"].get("matchLabels", {})
                    if ml:
                        client_labels = ml
                        break

        # Test port from ingress rule (default 80)
        test_port = 80
        if ingress_rules:
            ports = ingress_rules[0].get("ports", [])
            if ports:
                test_port = ports[0].get("port", 80)

        if ingress_rules:
            # Selective allow: allowed-client → ALLOWED, unauth → BLOCKED
            tests = [
                ConnectivityTest(
                    description=f"allowed-client → server:{test_port} (expect ALLOWED)",
                    source="allowed-client", destination="server",
                    port=test_port, expected_allowed=True,
                ),
                ConnectivityTest(
                    description=f"unauth-client → server:{test_port} (expect BLOCKED)",
                    source="unauth-client", destination="server",
                    port=test_port, expected_allowed=False,
                ),
            ]
        else:
            # Deny-all ingress: any client → BLOCKED
            tests = [
                ConnectivityTest(
                    description=f"any-client → server:{test_port} (expect BLOCKED — deny-all)",
                    source="any-client", destination="server",
                    port=test_port, expected_allowed=False,
                )
            ]
        return server_labels, client_labels, tests, "ingress"

    # ── EGRESS-ONLY policies ──────────────────────────────────────────────────
    if "Egress" in policy_types:
        server_labels: dict = {"app": "external-server"}
        client_labels = _extract_labels(info.get("pod_selector", {})) or {}

        if not egress_rules:
            # Deny-all egress: client (policy_ns) → external server → BLOCKED
            tests = [
                ConnectivityTest(
                    description="egress-client → external-server:80 (expect BLOCKED — deny-all egress)",
                    source="egress-client", destination="external-server",
                    port=80, expected_allowed=False,
                )
            ]
        elif _is_allow_all_except(egress_rules):
            # Allow-all-except-CIDR: test server is at 10.244.x.x (cluster IP)
            # which is NOT in the blocked CIDR (100.0.x.x) → should be ALLOWED
            tests = [
                ConnectivityTest(
                    description="egress-client → external-server:80 (expect ALLOWED — blocked CIDR is external only)",
                    source="egress-client", destination="external-server",
                    port=80, expected_allowed=True,
                )
            ]
        else:
            # Allow-only-specific-CIDR (e.g., 100.0.x.x):
            # test server at 10.244.x.x is NOT in allowed CIDR → BLOCKED
            tests = [
                ConnectivityTest(
                    description="egress-client → external-server:80 (expect BLOCKED — not in allowed CIDR)",
                    source="egress-client", destination="external-server",
                    port=80, expected_allowed=False,
                )
            ]
        return server_labels, client_labels, tests, "egress"

    # ── fallback ──────────────────────────────────────────────────────────────
    return {"app": "server"}, {"app": "allowed-client"}, [], "ingress"


# ── main entry point ──────────────────────────────────────────────────────────

def verify(yaml_text: str) -> VerifierReport:
    """Full verification: dry-run + optional runtime tests."""

    # 1. Syntax / API validation
    dry_ok, dry_err = _dry_run(yaml_text)
    if not dry_ok:
        return VerifierReport(dry_run_passed=False, dry_run_error=dry_err)

    # 2. Parse policy
    info = _extract_policy_info(yaml_text)
    if not info:
        return VerifierReport(
            dry_run_passed=True,
            dry_run_error="Could not parse YAML for runtime tests",
        )

    server_labels, client_labels, test_cases, topology = _derive_test_cases(info)
    policy_ns = info["namespace"]
    test_port = test_cases[0].port if test_cases else 80

    # 3. Prepare namespaces
    _ensure_namespace(policy_ns)
    _ensure_namespace(TEST_NAMESPACE_CLIENT)

    if topology == "egress":
        # ── EGRESS topology ──────────────────────────────────────────────────
        # Server lives OUTSIDE the policy namespace (in netpol-client).
        # Client lives INSIDE the policy namespace (egress rules apply to it).
        # Test: client (policy_ns) → server (external) — governed by egress policy.

        server_label_args = ",".join(f"{k}={v}" for k, v in server_labels.items())
        _delete_pod(TEST_NAMESPACE_CLIENT, "verify-ext-server")
        _kubectl(
            "run", "verify-ext-server",
            f"-n={TEST_NAMESPACE_CLIENT}",
            "--image=busybox:1.36",
            f"--labels={server_label_args}",
            "--restart=Never",
            "--command", "--",
            "sh", "-c", f"while true; do nc -lp {test_port}; done",
        )

        _delete_pod(policy_ns, "verify-egress-client")
        _kubectl(
            "run", "verify-egress-client",
            f"-n={policy_ns}",
            "--image=busybox:1.36",
            "--labels=app=egress-client",
            "--restart=Never",
            "--command", "--", "sleep", "300",
        )

        server_ready = _wait_pod_ready(TEST_NAMESPACE_CLIENT, "verify-ext-server")
        client_ready = _wait_pod_ready(policy_ns, "verify-egress-client")

        if not (server_ready and client_ready):
            _cleanup_egress(policy_ns)
            return VerifierReport(
                dry_run_passed=True,
                dry_run_error="Egress test pods did not become Ready in time",
            )

        # Apply policy
        with tempfile.NamedTemporaryFile(suffix=".yaml", mode="w", delete=False) as f:
            f.write(yaml_text)
            fname = f.name
        _kubectl("apply", "-f", fname)
        time.sleep(2)

        server_ip = _get_pod_ip(TEST_NAMESPACE_CLIENT, "verify-ext-server")

        results: list[ConnectivityTest] = []
        for tc in test_cases:
            actual = _can_connect(policy_ns, "verify-egress-client", server_ip, test_port)
            results.append(tc.model_copy(update={"actual_allowed": actual}))

        _cleanup_egress(policy_ns)
        return VerifierReport(dry_run_passed=True, runtime_tests=results)

    else:
        # ── INGRESS topology ─────────────────────────────────────────────────
        # Server and both clients are in the policy namespace.
        # podSelector-based from-rules can match clients by label.

        server_label_args = ",".join(f"{k}={v}" for k, v in server_labels.items())
        _delete_pod(policy_ns, "verify-server")
        _kubectl(
            "run", "verify-server",
            f"-n={policy_ns}",
            "--image=busybox:1.36",
            f"--labels={server_label_args}",
            "--restart=Never",
            "--command", "--",
            "sh", "-c", f"while true; do nc -lp {test_port}; done",
        )

        client_label_args = ",".join(f"{k}={v}" for k, v in client_labels.items())
        _delete_pod(policy_ns, "verify-allowed-client")
        _kubectl(
            "run", "verify-allowed-client",
            f"-n={policy_ns}",
            "--image=busybox:1.36",
            f"--labels={client_label_args}",
            "--restart=Never",
            "--command", "--", "sleep", "300",
        )

        _delete_pod(policy_ns, "verify-unauth-client")
        _kubectl(
            "run", "verify-unauth-client",
            f"-n={policy_ns}",
            "--image=busybox:1.36",
            "--labels=app=unauth-client",
            "--restart=Never",
            "--command", "--", "sleep", "300",
        )

        server_ready  = _wait_pod_ready(policy_ns, "verify-server")
        allowed_ready = _wait_pod_ready(policy_ns, "verify-allowed-client")
        unauth_ready  = _wait_pod_ready(policy_ns, "verify-unauth-client")

        if not (server_ready and allowed_ready and unauth_ready):
            _cleanup(policy_ns)
            return VerifierReport(
                dry_run_passed=True,
                dry_run_error="Ingress test pods did not become Ready in time",
            )

        # Apply policy
        with tempfile.NamedTemporaryFile(suffix=".yaml", mode="w", delete=False) as f:
            f.write(yaml_text)
            fname = f.name
        _kubectl("apply", "-f", fname)
        time.sleep(2)

        server_ip = _get_pod_ip(policy_ns, "verify-server")

        results = []
        for tc in test_cases:
            if tc.source in ("allowed-client", "client", "any-client"):
                client_pod = "verify-allowed-client"
            else:
                client_pod = "verify-unauth-client"

            actual = _can_connect(policy_ns, client_pod, server_ip, test_port)
            results.append(tc.model_copy(update={"actual_allowed": actual}))

        _cleanup(policy_ns)
        return VerifierReport(dry_run_passed=True, runtime_tests=results)


def _cleanup(policy_ns: str) -> None:
    """Remove ingress test pods and the applied network policy."""
    _delete_pod(policy_ns, "verify-server")
    _delete_pod(policy_ns, "verify-allowed-client")
    _delete_pod(policy_ns, "verify-unauth-client")
    _kubectl("delete", "networkpolicies", "--all", f"-n={policy_ns}",
             "--ignore-not-found=true")


def _cleanup_egress(policy_ns: str) -> None:
    """Remove egress test pods and the applied network policy."""
    _delete_pod(policy_ns, "verify-egress-client")
    _delete_pod(TEST_NAMESPACE_CLIENT, "verify-ext-server")
    _kubectl("delete", "networkpolicies", "--all", f"-n={policy_ns}",
             "--ignore-not-found=true")
