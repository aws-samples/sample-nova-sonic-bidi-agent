import {
  CognitoIdentityClient,
  GetIdCommand,
  GetCredentialsForIdentityCommand,
} from '@aws-sdk/client-cognito-identity';

// Internal state
let config = null;
let cachedCredentials = null;
let cachedExpiration = null;
const REFRESH_BUFFER_MS = 5 * 60 * 1000; // 5 minutes

/**
 * Stores Identity Pool configuration. Throws if any parameter is missing.
 * @param {{ identityPoolId: string, region: string, userPoolId: string }} params
 */
export function configureCredentials({ identityPoolId, region, userPoolId } = {}) {
  const missing = [];
  if (!identityPoolId) missing.push('identityPoolId');
  if (!region) missing.push('region');
  if (!userPoolId) missing.push('userPoolId');

  if (missing.length > 0) {
    throw new Error(
      `Missing required credential configuration: ${missing.join(', ')}`
    );
  }

  config = { identityPoolId, region, userPoolId };
  cachedCredentials = null;
  cachedExpiration = null;
}

/**
 * Returns temporary AWS credentials, using cache when valid.
 * Automatically refreshes if within 5 minutes of expiration.
 * @param {string} idToken - JWT ID token from Cognito User Pool
 * @returns {Promise<{ accessKeyId: string, secretAccessKey: string, sessionToken: string, expiration: Date }>}
 */
export async function getCredentials(idToken) {
  if (!config) {
    throw new Error('Credentials not configured. Call configureCredentials() first.');
  }
  if (!idToken) {
    throw new Error('idToken is required to obtain credentials.');
  }

  // Return cached credentials if still fresh (more than 5 min until expiry)
  if (cachedCredentials && cachedExpiration) {
    const timeUntilExpiry = cachedExpiration.getTime() - Date.now();
    if (timeUntilExpiry > REFRESH_BUFFER_MS) {
      return cachedCredentials;
    }
  }

  try {
    const client = new CognitoIdentityClient({ region: config.region });
    const providerName = `cognito-idp.${config.region}.amazonaws.com/${config.userPoolId}`;
    const logins = { [providerName]: idToken };

    // Step 1: Get Identity ID
    const getIdResponse = await client.send(
      new GetIdCommand({
        IdentityPoolId: config.identityPoolId,
        Logins: logins,
      })
    );

    // Step 2: Get credentials for the identity
    const credentialsResponse = await client.send(
      new GetCredentialsForIdentityCommand({
        IdentityId: getIdResponse.IdentityId,
        Logins: logins,
      })
    );

    const creds = credentialsResponse.Credentials;
    cachedCredentials = {
      accessKeyId: creds.AccessKeyId,
      secretAccessKey: creds.SecretKey,
      sessionToken: creds.SessionToken,
      expiration: creds.Expiration,
    };
    cachedExpiration = creds.Expiration;

    return cachedCredentials;
  } catch (error) {
    // Clear cache on failure
    cachedCredentials = null;
    cachedExpiration = null;

    if (error.name === 'NotAuthorizedException') {
      throw new Error('Not authorized. Your session may have expired. Please sign in again.');
    }
    if (error.name === 'ResourceNotFoundException') {
      throw new Error('Identity Pool not found. Please check your configuration.');
    }
    if (error.name === 'NetworkError' || error.message?.includes('fetch')) {
      throw new Error('Unable to connect. Please check your internet connection.');
    }
    throw new Error(
      error.message || 'Failed to obtain AWS credentials. Please try again.'
    );
  }
}

/**
 * Clears cached credentials (called on sign-out).
 */
export function clearCredentials() {
  cachedCredentials = null;
  cachedExpiration = null;
}
