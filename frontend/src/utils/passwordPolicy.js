export const PASSWORD_MIN_LENGTH = 8;

/**
 * Mirrors backend password policy (backend/app/auth/password_policy.py).
 * Backend enforcement remains authoritative.
 */
export const validatePasswordPolicy = (password) => {
  if (typeof password !== 'string' || password.length < PASSWORD_MIN_LENGTH) {
    return `Password must be at least ${PASSWORD_MIN_LENGTH} characters long.`;
  }
  if (!/[A-Za-z]/.test(password)) {
    return 'Password must contain at least one letter.';
  }
  if (!/[0-9]/.test(password)) {
    return 'Password must contain at least one digit.';
  }
  return null;
};
