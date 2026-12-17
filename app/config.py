import ipaddress
import os
from pathlib import Path
from urllib.parse import urlsplit


class Config:
    def __init__(self, overrides=None):
        env = os.environ | (overrides or {})
        if env.get("READER_REQUIRE_NON_ROOT") == "1" and os.geteuid() == 0:
            raise ValueError("Novel Reader container requires a non-root user")

        def integer(key, default, minimum=1, maximum=2**31 - 1):
            value = int(env.get(key, default))
            if not minimum <= value <= maximum:
                raise ValueError(f"Invalid {key}")
            return value

        def flag(key, default=True):
            value = env.get(key, str(default)).lower()
            if value not in ("true", "false"):
                raise ValueError(f"Invalid {key}")
            return value == "true"

        self.data = Path(env.get("DATA_PATH", "/data")).absolute()
        self.library = Path(env.get("LIBRARY_PATH", "/novels")).absolute()
        self.custom = Path(env.get("CUSTOM_PATH", "/custom")).absolute()
        if any(
            a == b or a in b.parents or b in a.parents
            for a, b in ((self.data, self.library), (self.data, self.custom), (self.custom, self.library))
        ):
            raise ValueError("Data, novels and custom paths must be disjoint")
        self.port = integer("PORT", 8080, maximum=65535)
        self.log_level = env.get("LOG_LEVEL", "info")
        if self.log_level not in ("critical", "error", "warning", "info"):
            raise ValueError("Invalid LOG_LEVEL")
        self.origin = env.get("PUBLIC_ORIGIN", "https://reader.example.invalid")
        parsed = urlsplit(self.origin)
        self.host = parsed.netloc
        if (
            not parsed.hostname
            or parsed.username
            or parsed.password
            or self.origin != f"{parsed.scheme}://{self.host}"
            or self.host != self.host.lower()
            or any(c.isspace() for c in self.host)
            or parsed.port == 0
        ):
            raise ValueError("Invalid PUBLIC_ORIGIN")
        self.secure = flag("COOKIE_SECURE")
        if not (
            parsed.scheme == "https"
            and self.secure
            or parsed.scheme == "http"
            and self.host.split(":")[0] == "127.0.0.1"
            and not self.secure
        ):
            raise ValueError("HTTPS and Secure cookies required outside local testing")
        if not self.secure and env.get("HOST_BIND", "127.0.0.1") != "127.0.0.1":
            raise ValueError("HTTP testing requires a loopback host bind")
        self.container = env.get("READER_REQUIRE_NON_ROOT") == "1"
        self.proxy = [
            ipaddress.ip_network(x.strip())
            for x in env.get("TRUSTED_PROXY_CIDRS", "").split(",")
            if x.strip()
        ]
        if any(n.prefixlen < (24 if n.version == 4 else 64) for n in self.proxy):
            raise ValueError("TRUSTED_PROXY_CIDRS must name a narrow proxy network")
        self.scan_start = flag("SCAN_ON_STARTUP")
        self.watch = flag("WATCH_LIBRARY")
        self.scan_interval = integer("SCAN_INTERVAL", 60)
        self.debounce = integer("SCAN_DEBOUNCE_MS", 1500) / 1000
        self.max_txt = integer("MAX_TXT_BYTES", 16 << 20, maximum=64 << 20)
        self.max_cover = integer("MAX_COVER_BYTES", 8 << 20, maximum=16 << 20)
        self.max_chunk = integer("MAX_CONTENT_CHUNK_UTF16", 262144, 1024, 1048576)
        self.totp = flag("TOTP_REQUIRED")
        self.session_life = integer("SESSION_LIFETIME", 604800)
        self.session_idle = integer("SESSION_IDLE_TIMEOUT", 86400, maximum=self.session_life)
        self.challenge_life = integer("AUTH_CHALLENGE_TTL", 300, maximum=900)
        self.bootstrap_user = env.get("BOOTSTRAP_ADMIN_USERNAME", "")
        self.bootstrap_file = env.get("BOOTSTRAP_ADMIN_PASSWORD_FILE", "")
        if bool(self.bootstrap_user) != bool(self.bootstrap_file):
            raise ValueError("Both bootstrap settings are required")
        self.rates = {
            "login-ip": (integer("LOGIN_IP_MAX_ATTEMPTS", 20), integer("LOGIN_RATE_WINDOW", 300)),
            "login": (integer("LOGIN_MAX_ATTEMPTS", 5), integer("LOGIN_RATE_WINDOW", 300)),
            "totp-ip": (integer("TOTP_IP_MAX_ATTEMPTS", 20), integer("TOTP_RATE_WINDOW", 300)),
            "totp": (integer("TOTP_MAX_ATTEMPTS", 5), integer("TOTP_RATE_WINDOW", 300)),
            "read": (integer("API_MAX_ATTEMPTS", 120), integer("API_RATE_WINDOW", 60)),
            "write": (integer("PROGRESS_MAX_ATTEMPTS", 30), integer("PROGRESS_RATE_WINDOW", 60)),
            "scan": (integer("ADMIN_SCAN_MAX_ATTEMPTS", 2), integer("ADMIN_SCAN_RATE_WINDOW", 60)),
        }
        self.max_json = integer("MAX_JSON_BYTES", 65536, maximum=1 << 20)
        self.save_interval = integer("PROGRESS_SAVE_INTERVAL_MS", 5000, 1000, 5000)
