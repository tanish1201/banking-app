import os


def _f(name, default):
    return float(os.getenv(name, default))


def _i(name, default):
    return int(os.getenv(name, default))


# Azure OpenAI
AOAI_ENDPOINT = os.getenv("AZURE_OPENAI_ENDPOINT", "")
AOAI_KEY = os.getenv("AZURE_OPENAI_API_KEY", "")
AOAI_API_VERSION = os.getenv("AZURE_OPENAI_API_VERSION", "2024-10-21")
CHAT_DEPLOYMENT = os.getenv("AZURE_OPENAI_CHAT_DEPLOYMENT", "chat")
EMBEDDING_DEPLOYMENT = os.getenv("AZURE_OPENAI_EMBEDDING_DEPLOYMENT", "embed")
# The embedding deployment may live in a different Azure OpenAI resource; empty = reuse the chat resource.
EMBEDDING_ENDPOINT = os.getenv("AZURE_OPENAI_EMBEDDING_ENDPOINT") or AOAI_ENDPOINT
EMBEDDING_KEY = os.getenv("AZURE_OPENAI_EMBEDDING_API_KEY") or AOAI_KEY
LLM_TIMEOUT_SECONDS = _f("LLM_TIMEOUT_SECONDS", "30")
LLM_MAX_RETRIES = _i("LLM_MAX_RETRIES", "3")

# RAG
CONTAINER = os.getenv("AZURE_STORAGE_CONTAINER", "bank-policies")
QDRANT_URL = os.getenv("QDRANT_URL", "http://qdrant:6333")
COLLECTION = os.getenv("QDRANT_COLLECTION", "bank_docs")
CHUNK_SIZE = _i("CHUNK_SIZE_TOKENS", "300")
CHUNK_OVERLAP = _i("CHUNK_OVERLAP_TOKENS", "40")
TOP_K = _i("TOP_K", "4")
SIMILARITY_THRESHOLD = _f("SIMILARITY_THRESHOLD", "0.40")

# Generation: policy Q&A wants determinism, explanations can be a little more natural
TEMPERATURE = _f("TEMPERATURE", "0.0")
TOP_P = _f("TOP_P", "1.0")
MAX_OUTPUT_TOKENS = _i("MAX_OUTPUT_TOKENS", "500")
EXPLAIN_TEMPERATURE = _f("EXPLAIN_TEMPERATURE", "0.3")
EXPLAIN_MAX_OUTPUT_TOKENS = _i("EXPLAIN_MAX_OUTPUT_TOKENS", "400")
MAX_INPUT_CHARS = _i("MAX_INPUT_CHARS", "2000")
CONFIDENCE_ESCALATION_THRESHOLD = _f("CONFIDENCE_ESCALATION_THRESHOLD", "0.5")
ABSTAIN_CONFIDENCE = _f("ABSTAIN_CONFIDENCE", "0.3")  # below this the model is saying "not in context"

# Prompts
PROMPTS_DIR = os.getenv("PROMPTS_DIR", "/app/prompts")
RAG_PROMPT_VERSION = os.getenv("RAG_PROMPT_VERSION", "v2")
EXPLAIN_PROMPT_VERSION = os.getenv("EXPLAIN_PROMPT_VERSION", "v1")

# Governance
AI_RATE_LIMIT_PER_MINUTE = _i("AI_RATE_LIMIT_PER_MINUTE", "10")

# Other services
ACCOUNT_URL = os.getenv("ACCOUNT_URL", "http://account-service:8000")
TRANSACTION_URL = os.getenv("TRANSACTION_URL", "http://transaction-service:8000")
DOCUMENT_URL = os.getenv("DOCUMENT_URL", "http://document-service:8000")
