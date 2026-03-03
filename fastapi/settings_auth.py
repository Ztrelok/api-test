# settings_auth.py
from pydantic import BaseModel
import os

class AuthSettings(BaseModel):
    # Toggle between RS256 (JWKS) and HS256 (shared secret)
    JWT_ALG: str = os.getenv("JWT_ALG", "RS256")  # "RS256" or "HS256"

    # For RS256:
    JWKS_URL: str | None = os.getenv("JWKS_URL")  # e.g., https://login.microsoftonline.com/<tenant>/discovery/v2.0/keys
    JWT_ISSUER: str | None = os.getenv("JWT_ISSUER")
    JWT_AUDIENCE: str | None = os.getenv("JWT_AUDIENCE")

    # For HS256:
    JWT_SECRET: str | None = os.getenv("JWT_SECRET")

    # Clock skew tolerance (seconds)
    LEEWAY: int = int(os.getenv("JWT_LEEWAY", "60"))

auth_settings = AuthSettings()