"""Central configuration for the multi-agent NetworkPolicy pipeline."""

OLLAMA_BASE_URL = "http://localhost:11434"

# Model assignments per agent role
GENERATOR_MODEL = "granite3-moe:latest"   # fast, good YAML structure
CRITIC_MODEL    = "granite3-moe:latest"   # reasoning + JSON output
REFINER_MODEL   = "granite3-moe:latest"     # code/YAML correction

# Pipeline settings
MAX_ITERATIONS   = 5
OLLAMA_TIMEOUT   = 120   # seconds per LLM call

# Kubernetes test settings
TEST_NAMESPACE        = "netpol-verify"
TEST_NAMESPACE_CLIENT = "netpol-client"
POD_READY_TIMEOUT     = 60   # seconds to wait for pods
CONNECTIVITY_TIMEOUT  = 5    # seconds for curl/nc test
