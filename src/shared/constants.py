"""Project constants.

Defines constants used throughout the code-assistant project.
"""

# Project Information
PROJECT_NAME = "code-assistant"
PROJECT_VERSION = "0.1.0"
PROJECT_AUTHOR = "Olga Moreira"
PROJECT_EMAIL = "olga.moreira@gmail.com"
PROJECT_REPOSITORY = "https://github.com/omoreira/code_assistant"
PROJECT_LICENSE = "MIT"

# Modules
MODULES = [
    "code_starter",
    "code_analyzer"
]

SHARED_PATHS = [
    "config",
    "shared",
    "docs",
    "tests"
]

#: Canonical folder layout of a repository built by this assistant (the
#: author's convention: ``docs``, ``ui``, ``assets``, ``data``, ``src`` ...).
#:
#: ``code_starter.skeleton`` creates these at **Initialize repo** time, next to
#: the directories declared in the starterfile's ``# REPOMAP``, so the user only
#: has to add the ``src``-specific folders. ``assets`` holds static files and
#: ``data`` is the SQLite data directory (see :data:`DEFAULT_DATA_DIR`).
#: Virtual-environment folders (``venv``, ``.venv``) are *not* listed here:
#: ``scripts/setup.sh`` creates them, and ``ui.core.project_scanner`` ignores
#: them while scanning.
DEFAULT_REPO_DIRECTORIES = (
    "docs",
    "scripts",
    "config",
    "ui",
    "assets",
    "data",
    "benchmark",
    "src",
    "src/tools",
    "src/shared",
    "src/data_handler",
    "src/assistant_contracts",
)

# LLM Configuration
DEFAULT_LLM_PROVIDER = "ollama"
DEFAULT_LLM_MODEL = "deepseek-coder:6.7b"

# Role-based LLM models
# Code analysis (structure, lint triage, explanation) uses Qwen2.5-Coder.
CODE_ANALYSIS_MODEL = "qwen2.5-coder:14b"
# Reasoning/debugging uses DeepSeek-R1.
REASONING_MODEL = "deepseek-r1:14b"
DEFAULT_LLM_ENDPOINT = "http://localhost:11434"
# Local model generation is slow; allow up to 10 minutes.
DEFAULT_LLM_TIMEOUT = 600
DEFAULT_LLM_TEMPERATURE = 0.7
DEFAULT_LLM_MAX_TOKENS = 2048

# Supported Languages
SUPPORTED_LANGUAGES = [
    "python",
    "javascript",
    "typescript",
    "java",
    "cpp",
    "c",
    "csharp",
    "go",
    "rust",
    "php",
]

# Supported LLM Providers
SUPPORTED_LLM_PROVIDERS = [
    "ollama",
    "openai",
    "claude",
    "huggingface",
]

# File Patterns
FILE_PATTERNS = {
    "python": "*.py",
    "javascript": "*.js",
    "typescript": "*.ts",
    "java": "*.java",
    "cpp": "*.cpp",
    "config": "*.yaml",
    "markdown": "*.md",
    "pseudocode": "*.pseudo",
    "json": "*.json",
}

# Default Paths
DEFAULT_OUTPUT_DIR = "./generated_projects"
DEFAULT_CONFIG_DIR = "./config"
#: Default SQLite data-storage directory for generated target projects,
#: relative to the target project root. Overridable via `paths.data_dir` in
#: config/defaults.yaml, the CODE_ASSISTANT_DATA_DIR / DATA_DIR env vars, or an
#: explicit `--data-dir` flag (highest precedence). See shared.paths_config.
DEFAULT_DATA_DIR = "data"
DEFAULT_DOCS_DIR = "./docs"
DEFAULT_TESTS_DIR = "./tests"

#: Project Assistant memory root: chat-run archives live in ``chat_runs_raw/``
#: and summary cells (``CODE*NCELL.json``) directly in this folder. Overridable
#: via `paths.memory_dir` in config/defaults.yaml, the OM_MEMORY_DIR environment
#: variable, or an explicit override. See shared.paths_config.
DEFAULT_MEMORY_DIR = "~/.sam_ai/external/om_coder/memory"
#: Where the post-builder cleanup moves converted ``.pseudo`` files.
#: Overridable via `paths.pseudo_outputs_dir` or OM_PSEUDO_OUTPUTS_DIR.
DEFAULT_PSEUDO_OUTPUTS_DIR = "~/.sam_ai/external/om_coder/outputs/pseudo"

# Logging Configuration
DEFAULT_LOG_LEVEL = "INFO"
DEFAULT_LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
DEFAULT_LOG_FILE = "code_assistant.log"

# Code Generation Settings
DEFAULT_INDENT = 4
DEFAULT_LINE_LENGTH = 88
DEFAULT_CODE_STYLE = "black"

# Testing
DEFAULT_TEST_FRAMEWORK = "pytest"
DEFAULT_TEST_TIMEOUT = 300

# Error Messages
ERROR_MESSAGES = {
    "llm_unavailable": "LLM API not available. Ensure ollama is running.",
    "config_not_found": "Configuration file not found.",
    "file_not_found": "File not found: {filepath}",
    "invalid_input": "Invalid input provided.",
    "invalid_config": "Invalid configuration.",
}

# Success Messages
SUCCESS_MESSAGES = {
    "project_created": "Project created successfully.",
    "files_generated": "Files generated successfully.",
    "config_loaded": "Configuration loaded successfully.",
    "tests_passed": "All tests passed.",
}

# Feature Flags
FEATURES = {
    "syntax_highlighting": True,
    "color_output": True,
    "interactive_mode": True,
    "progress_bars": True,
    "ai_code_generation": True,
    "automatic_testing": False,
    "continuous_integration": False,
}

# API Endpoints
API_ENDPOINTS = {
    "ollama_generate": "/api/generate",
    "ollama_tags": "/api/tags",
    "ollama_pull": "/api/pull",
}

# Timeouts (in seconds)
TIMEOUTS = {
    "default": 30,
    "long": 300,
    "short": 5,
    "llm": 600,
    "api": 30,
}

# Retry Configuration
RETRY_CONFIG = {
    "max_retries": 3,
    "backoff_factor": 1,
    "status_forcelist": [429, 500, 502, 503, 504],
}


