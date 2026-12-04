"""Runtime configuration. Env vars (prefixed AUDIT_) or .env file."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Global configuration resolved from env + defaults."""

    model_config = SettingsConfigDict(
        env_prefix="AUDIT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    data_dir: Path = Field(default=Path("data"))
    db_path: Path = Field(default=Path("data/audit.db"))
    blob_dir: Path = Field(default=Path("data/blobs"))
    log_dir: Path = Field(default=Path("data/logs"))

    # Log an API request that takes at least this many milliseconds.
    # Nothing timed requests before, so a slow endpoint was indistinguishable
    # from a fast one until somebody waited for it. High enough that a normal
    # session logs nothing; set to 0 to time every request.
    slow_request_ms: float = 1000.0

    # Crawler
    default_rps: float = 2.0
    request_timeout_s: float = 30.0
    user_agent: str = "axcess/0.1 (+local accessibility audit)"

    # OCR (Phase 3)
    ocr_language: str = "eng"
    ocr_min_confidence: float = 60.0
    ocr_min_word_count: int = 3

    # VLM (Phase 4)
    ollama_base_url: str = "http://localhost:11434"
    vlm_model: str = "qwen3-vl:2b-instruct"
    vlm_concurrency: int = 1
    vlm_prompt_name: str = "classify_v1.txt"

    # Which local model service the scan-analysis checks and AI fix
    # suggestions talk to (``audit.ai.model_client``). "ollama" (the
    # default) uses ``ollama_base_url``; "llama_cpp" uses a ``llama-server``
    # at ``llama_cpp_url``, or through the UNIX socket ``llama_cpp_socket``
    # when one is set. A future report chat must get its own provider
    # setting, never this one, so changing a chat model cannot change how a
    # finished report was produced (AGENTS.md).
    model_backend: Literal["ollama", "llama_cpp"] = "ollama"
    llama_cpp_url: str = "http://127.0.0.1:8080"
    llama_cpp_socket: Path | None = None
    # Windows only: model name -> URL of the llama-server that runs just
    # that model (``ModelRoutingTransport``); set by the desktop app.
    llama_cpp_routes: dict[str, str] | None = None
    # The desktop app's own llama.cpp builds (``resources/llama-runtime``,
    # one folder per accelerator), set by the desktop shell. Unset when
    # running from source: the AI setup then downloads the same pinned
    # build into the data folder.
    llama_server_dir: Path | None = None

    # Alt text checks on the report's Images tab: a person asks the local
    # model about one image's alt text after the scan. Empty means off, and
    # no image is sent anywhere. Kept apart from ``vlm_model`` on purpose:
    # changing this model must not change how a completed scan was analysed.
    # The check goes to ``ollama_base_url`` above, and stays off unless that
    # is a loopback address (localhost or 127.0.0.1) and the model is not an
    # Ollama cloud model (tag "cloud" or "...-cloud"), so nothing leaves this
    # computer.
    alt_check_model: str = ""
    alt_check_timeout_s: float = Field(default=90.0, ge=5.0, le=600.0)
    # AI fix suggestions (on demand, per occurrence). Off until an
    # administrator turns them on. The models are deliberately separate from
    # the scan-analysis models above and in ``analyzer_models.yaml``, so
    # changing them can never change how a finished report was produced.
    # They talk only to the model service chosen by ``model_backend`` above
    # (the desktop app's private llama.cpp service, or Ollama). Axcess never
    # downloads a model by itself: only the desktop app's Settings > AI
    # features page does, after the person chooses a size (``audit.ai``).
    suggestions_enabled: bool = False
    suggestion_text_model: str = "qwen2.5-coder:7b-instruct"
    suggestion_vision_model: str = "qwen2.5vl:7b"
    # The whole suggestion, its second try included. 300 s: on a laptop
    # without a separate graphics card a local model writes 10-16 tokens a
    # second, and an answer that needs its second try took over 150 s; at
    # 120 s it failed as "Could not write a suggestion" (2026-11-18). Stop
    # ends a wait sooner.
    suggestion_timeout_s: float = Field(default=300.0, ge=10.0, le=600.0)
    # Sent with each fix-suggestion request. None: not sent, so the model's
    # own sampling applies (your own model with recommended settings).
    suggestion_temperature: float | None = 0.0
    suggestion_queue_max: int = Field(default=20, ge=1, le=200)

    # Set by the desktop app (``AUDIT_DESKTOP=1``). Turns on the optional AI
    # setup page, which can download a pinned Ollama and models into
    # ``data_dir/ai`` after the person asks for it. Its choices are layered
    # over the AI settings above by ``audit.ai.state.effective_settings``.
    desktop: bool = False

    # Hosting / access control. Empty by default: the server answers only
    # requests from this computer (loopback client and Host, see
    # ``audit.web.access``). Set ``AUDIT_ACCESS_TOKEN`` to serve other
    # devices (docs/hosting.md); every request must then carry it.
    # ``audit serve`` refuses an address other than loopback without it.
    access_token: str = ""
    # Turns the access gate off (``audit.web.access``). For the test suite
    # only: ``tests/conftest.py`` sets it once for every test, and the
    # gate's own tests turn it back on. Never set it for a real server.
    test_skip_access_checks: bool = False
    # Serves the API's documentation pages (``/docs``, ``/redoc``) and
    # ``/openapi.json``. For development only (``make run`` sets it): a
    # desktop or hosted server does not publish its whole API surface
    # (review M2, ``audit.web.security_headers``).
    api_docs: bool = False

    # Protected (manually authenticated) scans deliberately sit behind a
    # stronger boundary than the optional shared LAN token above.  They are
    # disabled unless an identity-aware proxy is explicitly configured.  The
    # proxy signs the short-lived identity headers that the application
    # verifies; this avoids treating a forwarded header as proof of identity.
    protected_scans_enabled: bool = False
    protected_identity_header: str = "x-axcess-identity"
    protected_groups_header: str = "x-axcess-groups"
    protected_timestamp_header: str = "x-axcess-timestamp"
    # A proxy-issued, high-entropy assertion identifier.  It is covered by
    # the identity HMAC and gives state-changing browser requests a real
    # replay key; a second-resolution timestamp alone is not unique enough.
    protected_identity_nonce_header: str = "x-axcess-identity-nonce"
    protected_signature_header: str = "x-axcess-signature"
    protected_proxy_hmac_secret: SecretStr = SecretStr("")
    protected_required_group: str = "axcess-protected-scan"
    protected_identity_max_age_s: int = Field(default=60, ge=10, le=300)
    protected_identity_replay_max_entries: int = Field(default=10_000, ge=100, le=100_000)
    # Exact public HTTPS origin used in companion commands. It is separate
    # from a request Host header so a proxy/client cannot make Axcess issue a
    # command which connects to an attacker-controlled or plaintext origin.
    protected_public_origin: str = ""
    # Companion endpoints sit behind a different reverse-proxy boundary than
    # browser identity assertions.  mTLS verification/fingerprint headers are
    # only meaningful when the proxy signs them with this separate secret;
    # otherwise a client that can reach the application listener could forge
    # both headers.  Keep this credential distinct from the human identity
    # proxy secret so either integration can be rotated independently.
    protected_agent_cert_header: str = "x-ssl-client-fingerprint"
    protected_agent_verify_header: str = "x-ssl-client-verify"
    protected_agent_proxy_timestamp_header: str = "x-axcess-agent-timestamp"
    protected_agent_proxy_nonce_header: str = "x-axcess-agent-nonce"
    protected_agent_proxy_body_sha256_header: str = "x-axcess-agent-body-sha256"
    protected_agent_proxy_signature_header: str = "x-axcess-agent-signature"
    protected_agent_proxy_hmac_secret: SecretStr = SecretStr("")
    protected_agent_proxy_max_age_s: int = Field(default=60, ge=10, le=300)
    protected_agent_proxy_replay_max_entries: int = Field(default=10_000, ge=100, le=100_000)
    # FastAPI otherwise parses a JSON body before a protected endpoint can
    # authenticate it.  Keep the pre-auth attack surface deliberately small;
    # the server applies this cap while streaming both known-length and
    # chunked protected requests, before Pydantic/JSON decoding.
    protected_request_body_max_bytes: int = Field(default=1_000_000, ge=1024, le=10_000_000)
    protected_kms_key_id: str = "axcess-protected-evidence"
    # Deployment-owned factory in ``package.module:callable`` form. It is
    # loaded only inside the trusted Axcess process and must return a
    # ``ProtectedVault`` around the U-M-approved, per-scan-revocable KMS
    # adapter. The value is a module reference, never a credential; provider
    # authentication belongs to its approved workload/secret-manager channel.
    protected_kms_vault_factory: str = ""
    # Local KMS is exclusively a development/test adapter.  A production
    # deployment supplies a KeyWrappingKms implementation to ``create_app``;
    # protected routes stay unavailable if neither is configured.
    protected_local_kms_seed: SecretStr = SecretStr("")
    protected_allow_local_kms: bool = False

    def ensure_dirs(self) -> None:
        """Create runtime directories if missing, readable by their owner only."""
        for p in (self.data_dir, self.blob_dir, self.log_dir):
            make_private_dir(p)


def make_private_dir(path: Path) -> None:
    """Create ``path`` readable only by its owner (0700), or tighten it.

    Security review 2026-12-03, M5: reports, screenshots and logs hold the
    scanned sites' content, and step 3b writes the server's per-launch key
    here, so other accounts on the computer must not read them. An existing
    folder loses its group and other permissions too, so installs made
    before this change are covered. Only ``path`` itself: parent folders
    are the person's own choice. On Windows, permission bits do not apply;
    the desktop app's data folder there is already in the person's profile.
    """

    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "nt":
        return
    mode = path.stat().st_mode & 0o777
    if mode & 0o077:
        path.chmod(mode & 0o700)


def get_settings() -> Settings:
    """Build a fresh Settings instance (caller may cache)."""
    return Settings()
