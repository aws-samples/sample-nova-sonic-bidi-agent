import {
  CognitoUserPool,
  CognitoUser,
  AuthenticationDetails,
  CognitoUserAttribute,
} from 'amazon-cognito-identity-js';

let userPool = null;

/**
 * Maps Cognito SDK error codes to user-friendly messages.
 */
export function mapAuthError(err) {
  if (!err) {
    return 'An unknown error occurred.';
  }

  const code = err.code || err.name || '';
  const message = err.message || '';

  switch (code) {
    case 'UsernameExistsException':
      return 'An account with this email already exists.';
    case 'InvalidPasswordException':
      return message || 'Password does not meet requirements.';
    case 'NotAuthorizedException':
      return message || 'Incorrect email or password.';
    case 'UserNotFoundException':
      return 'No account found with this email.';
    case 'UserNotConfirmedException':
      return 'Please confirm your email before signing in.';
    case 'CodeMismatchException':
      return 'Invalid confirmation code. Please try again.';
    case 'ExpiredCodeException':
      return 'Confirmation code has expired. Please request a new one.';
    case 'LimitExceededException':
      return 'Too many attempts. Please try again later.';
    case 'NetworkError':
      return 'Unable to connect. Please check your internet connection.';
    default:
      if (message && typeof message === 'string' && message.length > 0) {
        return message;
      }
      return 'An unexpected error occurred. Please try again.';
  }
}

/**
 * Initializes the CognitoUserPool instance.
 * Throws if required parameters are missing.
 */
export function configureAuth({ userPoolId, clientId } = {}) {
  if (!userPoolId) {
    throw new Error('Missing required configuration: userPoolId');
  }
  if (!clientId) {
    throw new Error('Missing required configuration: clientId');
  }

  userPool = new CognitoUserPool({
    UserPoolId: userPoolId,
    ClientId: clientId,
  });
}

/**
 * Registers a new user with the Cognito User Pool.
 * @param {string} email
 * @param {string} password
 * @returns {Promise<{ userConfirmed: boolean }>}
 */
export function signUp(email, password) {
  return new Promise((resolve, reject) => {
    if (!userPool) {
      return reject('Auth is not configured. Call configureAuth() first.');
    }

    const attributeList = [
      new CognitoUserAttribute({ Name: 'email', Value: email }),
    ];

    userPool.signUp(email, password, attributeList, null, (err, result) => {
      if (err) {
        return reject(mapAuthError(err));
      }
      resolve({ userConfirmed: result.userConfirmed });
    });
  });
}

/**
 * Confirms a user's registration with a verification code.
 * @param {string} email
 * @param {string} code
 * @returns {Promise<void>}
 */
export function confirmSignUp(email, code) {
  return new Promise((resolve, reject) => {
    if (!userPool) {
      return reject('Auth is not configured. Call configureAuth() first.');
    }

    const cognitoUser = new CognitoUser({
      Username: email,
      Pool: userPool,
    });

    cognitoUser.confirmRegistration(code, true, (err, result) => {
      if (err) {
        return reject(mapAuthError(err));
      }
      resolve();
    });
  });
}

/**
 * Authenticates a user and returns the JWT ID token.
 * Handles the NEW_PASSWORD_REQUIRED challenge for admin-created users.
 * @param {string} email
 * @param {string} password
 * @param {string} [newPassword] - If provided, completes the new password challenge
 * @returns {Promise<{ idToken: string, email: string } | { challengeName: string, cognitoUser: object }>}
 */
export function signIn(email, password, newPassword) {
  return new Promise((resolve, reject) => {
    if (!userPool) {
      return reject('Auth is not configured. Call configureAuth() first.');
    }

    const cognitoUser = new CognitoUser({
      Username: email,
      Pool: userPool,
    });

    // If newPassword is provided, we're completing a NEW_PASSWORD_REQUIRED challenge
    if (newPassword && cognitoUser.Session) {
      cognitoUser.completeNewPasswordChallenge(newPassword, {}, {
        onSuccess: (session) => {
          const idToken = session.getIdToken().getJwtToken();
          const payload = session.getIdToken().decodePayload();
          resolve({ idToken, email: payload.email || email });
        },
        onFailure: (err) => reject(mapAuthError(err)),
      });
      return;
    }

    const authDetails = new AuthenticationDetails({
      Username: email,
      Password: password,
    });

    cognitoUser.authenticateUser(authDetails, {
      onSuccess: (session) => {
        const idToken = session.getIdToken().getJwtToken();
        const payload = session.getIdToken().decodePayload();
        resolve({
          idToken,
          email: payload.email || email,
        });
      },
      onFailure: (err) => {
        reject(mapAuthError(err));
      },
      newPasswordRequired: (userAttributes) => {
        // Return the challenge info so the UI can prompt for a new password
        resolve({
          challengeName: 'NEW_PASSWORD_REQUIRED',
          cognitoUser,
          userAttributes,
        });
      },
    });
  });
}

/**
 * Completes the NEW_PASSWORD_REQUIRED challenge.
 * @param {object} cognitoUser - The CognitoUser object from the signIn challenge response
 * @param {string} newPassword - The new password to set
 * @returns {Promise<{ idToken: string, email: string }>}
 */
export function completeNewPassword(cognitoUser, newPassword) {
  return new Promise((resolve, reject) => {
    cognitoUser.completeNewPasswordChallenge(newPassword, {}, {
      onSuccess: (session) => {
        const idToken = session.getIdToken().getJwtToken();
        const payload = session.getIdToken().decodePayload();
        resolve({
          idToken,
          email: payload.email || cognitoUser.getUsername(),
        });
      },
      onFailure: (err) => {
        reject(mapAuthError(err));
      },
    });
  });
}

/**
 * Signs out the current user and clears the local session.
 */
export function signOut() {
  if (!userPool) {
    return;
  }
  const currentUser = userPool.getCurrentUser();
  if (currentUser) {
    currentUser.signOut();
  }
}

/**
 * Restores the current session if a valid one exists.
 * @returns {Promise<{ idToken: string, email: string } | null>}
 */
export function getCurrentSession() {
  return new Promise((resolve) => {
    if (!userPool) {
      return resolve(null);
    }

    const currentUser = userPool.getCurrentUser();
    if (!currentUser) {
      return resolve(null);
    }

    currentUser.getSession((err, session) => {
      if (err || !session || !session.isValid()) {
        return resolve(null);
      }

      const idToken = session.getIdToken().getJwtToken();
      const payload = session.getIdToken().decodePayload();
      resolve({
        idToken,
        email: payload.email || currentUser.getUsername(),
      });
    });
  });
}
