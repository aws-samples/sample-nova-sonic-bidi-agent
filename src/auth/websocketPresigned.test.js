import { presignWebSocketUrl } from './websocketPresigned';

const validCredentials = {
  accessKeyId: 'AKIAIOSFODNN7EXAMPLE',
  secretAccessKey: 'wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY',
  sessionToken: 'FwoGZXIvYXdzEBYaDHqa0AP1',
};

const validEndpoint = 'wss://agentcore.us-east-1.amazonaws.com/agent-runtime/invoke';
const validRegion = 'us-east-1';

describe('presignWebSocketUrl', () => {
  it('produces a wss:// URL with SigV4 query parameters', async () => {
    const url = await presignWebSocketUrl({
      credentials: validCredentials,
      endpoint: validEndpoint,
      region: validRegion,
    });

    expect(url).toMatch(/^wss:\/\//);
    expect(url).toContain('X-Amz-Credential');
    expect(url).toContain('bedrock-agentcore');
    expect(url).toContain('X-Amz-Expires=3600');
    expect(url).toContain('X-Amz-Signature');
    expect(url).toContain('X-Amz-Security-Token');
  });

  it('includes the correct region in X-Amz-Credential', async () => {
    const url = await presignWebSocketUrl({
      credentials: validCredentials,
      endpoint: validEndpoint,
      region: 'eu-west-1',
    });

    expect(url).toContain('eu-west-1');
    expect(url).toContain('bedrock-agentcore');
  });

  it('throws when credentials object is missing', async () => {
    await expect(
      presignWebSocketUrl({ credentials: null, endpoint: validEndpoint, region: validRegion })
    ).rejects.toThrow('Credentials object is required');
  });

  it('throws when accessKeyId is empty', async () => {
    await expect(
      presignWebSocketUrl({
        credentials: { ...validCredentials, accessKeyId: '' },
        endpoint: validEndpoint,
        region: validRegion,
      })
    ).rejects.toThrow('Missing or empty credential fields: accessKeyId');
  });

  it('throws when secretAccessKey is missing', async () => {
    await expect(
      presignWebSocketUrl({
        credentials: { accessKeyId: 'AKIA', sessionToken: 'tok' },
        endpoint: validEndpoint,
        region: validRegion,
      })
    ).rejects.toThrow('Missing or empty credential fields: secretAccessKey');
  });

  it('throws when multiple credential fields are missing', async () => {
    await expect(
      presignWebSocketUrl({
        credentials: {},
        endpoint: validEndpoint,
        region: validRegion,
      })
    ).rejects.toThrow('Missing or empty credential fields: accessKeyId, secretAccessKey, sessionToken');
  });

  it('throws when endpoint is missing', async () => {
    await expect(
      presignWebSocketUrl({ credentials: validCredentials, endpoint: '', region: validRegion })
    ).rejects.toThrow('Endpoint URL is required');
  });

  it('throws when region is missing', async () => {
    await expect(
      presignWebSocketUrl({ credentials: validCredentials, endpoint: validEndpoint, region: '' })
    ).rejects.toThrow('Region is required');
  });
});
