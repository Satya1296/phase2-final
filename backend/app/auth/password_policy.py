from app.config import PASSWORD_MIN_LENGTH


def validate_password_policy(password: str) -> str:
    """
    Enforce backend-authoritative password policy:
    - Minimum 8 characters (configurable via PASSWORD_MIN_LENGTH >= 8)
    - At least one letter
    - At least one digit
    Returns a clear, non-sensitive error message when invalid.
    """
    if not isinstance(password, str) or len(password) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"Password must be at least {PASSWORD_MIN_LENGTH} characters long.")
    if not any(ch.isalpha() for ch in password):
        raise ValueError("Password must contain at least one letter.")
    if not any(ch.isdigit() for ch in password):
        raise ValueError("Password must contain at least one digit.")
    return password
