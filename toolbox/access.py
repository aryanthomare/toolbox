import jwt


class CloudflareAccess:
    """Checks the signed pass that Cloudflare Access adds to a request after someone logs in."""

    def __init__(self, team: str, aud: str):
        self.issuer = f"https://{team}.cloudflareaccess.com"
        self.aud = aud
        # Cloudflare may refuse Python's default User-Agent.
        self.keys = jwt.PyJWKClient(
            f"{self.issuer}/cdn-cgi/access/certs", headers={"User-Agent": "toolbox"}, timeout=10
        )

    def is_person(self, token: str) -> bool:
        """Raises PyJWKClientConnectionError if Cloudflare's keys can't be fetched."""
        try:
            claims = jwt.decode(
                token,
                self.keys.get_signing_key_from_jwt(token).key,
                algorithms=["RS256"],
                audience=self.aud,
                issuer=self.issuer,
                options={"require": ["exp", "aud", "iss"]},
            )
        except jwt.PyJWKClientConnectionError:
            raise
        except jwt.PyJWTError:
            return False
        return bool(claims.get("email"))  # an agent's service token has no email
