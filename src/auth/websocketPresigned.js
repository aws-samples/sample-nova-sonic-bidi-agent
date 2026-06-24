import { SignatureV4 } from '@aws-sdk/signature-v4';
import { Sha256 } from '@aws-crypto/sha256-js';
import { HttpRequest } from '@smithy/protocol-http';

const SERVICE_NAME = 'bedrock-agentcore';
const EXPIRATION_SECONDS = 3600;

/**
 * Validates that credentials contain all required non-empty fields.
 * @param {object} credentials
 * @throws {Error} if any field is missing or empty
 */
function validateCredentials(credentials) {
  if (!credentials || typeof credentials !== 'object') {
    throw new Error('Credentials object is required');
  }

  const requiredFields = ['accessKeyId', 'secretAccessKey', 'sessionToken'];
  const missing = requiredFields.filter(
    (field) => !credentials[field] || typeof credentials[field] !== 'string' || credentials[field].trim() === ''
  );

  if (missing.length > 0) {
    throw new Error(`Missing or empty credential fields: ${missing.join(', ')}`);
  }
}

/**
 * Generates a SigV4 pre-signed WebSocket URL for AgentCore.
 *
 * @param {object} params
 * @param {object} params.credentials - { accessKeyId, secretAccessKey, sessionToken }
 * @param {string} params.endpoint - The AgentCore WebSocket endpoint URL
 * @param {string} params.region - AWS region
 * @returns {Promise<string>} Pre-signed WSS URL with 1-hour expiration
 */
export async function presignWebSocketUrl({ credentials, endpoint, region }) {
  validateCredentials(credentials);

  if (!endpoint || typeof endpoint !== 'string' || endpoint.trim() === '') {
    throw new Error('Endpoint URL is required');
  }

  if (!region || typeof region !== 'string' || region.trim() === '') {
    throw new Error('Region is required');
  }

  const url = new URL(endpoint);

  const signer = new SignatureV4({
    service: SERVICE_NAME,
    region,
    credentials: {
      accessKeyId: credentials.accessKeyId,
      secretAccessKey: credentials.secretAccessKey,
      sessionToken: credentials.sessionToken,
    },
    sha256: Sha256,
  });

  // Pass the raw (unencoded) path to the signer. SigV4 canonicalization
  // URI-encodes the path internally for signature computation. If we
  // pre-encode the ARN, the signer double-encodes it (%3A → %253A) and
  // the signature won't match what the server computes.
  const request = new HttpRequest({
    method: 'GET',
    protocol: url.protocol,
    hostname: url.hostname,
    port: url.port ? Number(url.port) : undefined,
    path: url.pathname,
    query: Object.fromEntries(url.searchParams),
    headers: {
      host: url.hostname,
    },
  });

  const signed = await signer.presign(request, {
    expiresIn: EXPIRATION_SECONDS,
  });

  const signedUrl = new URL(`wss://${signed.hostname}${signed.path}`);
  if (signed.query) {
    for (const [key, value] of Object.entries(signed.query)) {
      signedUrl.searchParams.set(key, value);
    }
  }

  return signedUrl.toString();
}
