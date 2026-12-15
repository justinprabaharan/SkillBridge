/**
 * Provider-neutral OIDC Authorization Code + PKCE client.
 *
 * Nothing here issues tokens: the browser redirects to the configured identity
 * provider, exchanges the authorization code, and keeps the short-lived access
 * token in session storage. Configure VITE_OIDC_* for a hosted provider. When no
 * provider is configured, the loopback development identity is used instead so
 * the local demo keeps working.
 *
 * Cognito is supported as a provider-aware variant: it uses the managed login
 * domain for /logout (client_id + logout_uri) and validates Cognito access
 * tokens on the backend (token_use=access, client_id) rather than an aud claim.
 * ID tokens are verified against the issuer's JWKS before any token is stored.
 * No client secret is ever read or stored.
 */

interface OidcEnvironment {
  VITE_OIDC_ISSUER?: string;
  VITE_OIDC_CLIENT_ID?: string;
  VITE_OIDC_REDIRECT_URI?: string;
  VITE_OIDC_SCOPE?: string;
  VITE_OIDC_AUDIENCE?: string;
  VITE_OIDC_PROVIDER?: string;
  VITE_COGNITO_DOMAIN?: string;
  VITE_OIDC_LOGOUT_REDIRECT_URI?: string;
  VITE_OIDC_GOOGLE_IDP?: string;
  VITE_DEV_IDENTITY?: string;
}

const env = (import.meta.env || {}) as OidcEnvironment;

function normalizeUrl(value: string): string {
  return value.trim().replace(/\/+$/, "");
}

const issuer = normalizeUrl(env.VITE_OIDC_ISSUER || "");
const clientId = (env.VITE_OIDC_CLIENT_ID || "").trim();
const configuredRedirect = (env.VITE_OIDC_REDIRECT_URI || "").trim();
const scope = (env.VITE_OIDC_SCOPE || "openid profile email").trim();
const audience = (env.VITE_OIDC_AUDIENCE || "").trim();
const providerSetting = (env.VITE_OIDC_PROVIDER || "auto").trim().toLowerCase();
const cognitoDomain = normalizeUrl(env.VITE_COGNITO_DOMAIN || "");
const logoutRedirect = (env.VITE_OIDC_LOGOUT_REDIRECT_URI || "").trim();

const COGNITO_ISSUER_PATTERN =
  /^https:\/\/cognito-idp\.[a-z0-9-]+\.amazonaws\.com\/[^/]+$/;

function looksLikeCognitoIssuer(value: string): boolean {
  return COGNITO_ISSUER_PATTERN.test(value);
}

const useCognito =
  providerSetting === "cognito" ||
  (providerSetting !== "generic" && looksLikeCognitoIssuer(issuer));

export const oidcProvider: "cognito" | "generic" = useCognito ? "cognito" : "generic";
export const oidcConfigured = Boolean(issuer && clientId);
export const developmentIdentity = env.VITE_DEV_IDENTITY || "development-user";

function resolveGoogleIdentityProvider(): string {
  const configured = (env.VITE_OIDC_GOOGLE_IDP || "").trim();
  if (configured.toLowerCase() === "none" || configured.toLowerCase() === "false") {
    return "";
  }
  if (configured) return configured;
  // Cognito federates a provider literally named "Google" by default.
  return oidcProvider === "cognito" ? "Google" : "";
}

const googleIdentityProvider = resolveGoogleIdentityProvider();
export const googleSignInAvailable = Boolean(oidcConfigured && googleIdentityProvider);

const STORAGE = {
  accessToken: "skillbridge.access_token",
  idToken: "skillbridge.id_token",
  refreshToken: "skillbridge.refresh_token",
  expiresAt: "skillbridge.expires_at",
  state: "skillbridge.oidc_state",
  verifier: "skillbridge.oidc_verifier",
  nonce: "skillbridge.oidc_nonce",
  returnTo: "skillbridge.return_to",
} as const;

// Cognito signs ID tokens with RS256.  ES256 is kept for generic OIDC
// providers, matching the backend allowlist.  Symmetric and "none" algorithms
// are never accepted.
const ID_TOKEN_ALGORITHMS = ["RS256", "ES256"] as const;
type IdTokenAlgorithm = (typeof ID_TOKEN_ALGORITHMS)[number];

const JWKS_CACHE_TTL_MS = 5 * 60 * 1000;
const JWKS_ROTATION_REFRESH_MS = 10 * 1000;
const ID_TOKEN_CLOCK_SKEW_SECONDS = 60;
const MAX_ID_TOKEN_LENGTH = 8192;

interface Discovery {
  issuer: string;
  authorization_endpoint: string;
  token_endpoint: string;
  jwks_uri?: string;
  end_session_endpoint?: string;
}

interface TokenResponse {
  access_token: string;
  id_token?: string;
  refresh_token?: string;
  expires_in?: number;
}

let discoveryCache: Discovery | null = null;
let unauthorizedHandler: (() => void) | null = null;

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

export function notifyUnauthorized(): void {
  clearSession();
  unauthorizedHandler?.();
}

function redirectUri(): string {
  return configuredRedirect || `${window.location.origin}${window.location.pathname}`;
}

function logoutUri(): string {
  return logoutRedirect || redirectUri();
}

function base64Url(bytes: Uint8Array): string {
  let binary = "";
  bytes.forEach((byte) => { binary += String.fromCharCode(byte); });
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function randomString(length = 48): string {
  const bytes = new Uint8Array(length);
  crypto.getRandomValues(bytes);
  return base64Url(bytes);
}

async function sha256(value: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return base64Url(new Uint8Array(digest));
}

function isLoopbackHostname(hostname: string): boolean {
  return hostname === "127.0.0.1" || hostname === "localhost" ||
    hostname === "[::1]" || hostname === "::1";
}

function issuerAllowsHttp(): boolean {
  try {
    const parsed = new URL(issuer);
    return parsed.protocol === "http:" && isLoopbackHostname(parsed.hostname);
  } catch {
    return false;
  }
}

function validatedEndpoint(raw: unknown, label: string, allowHttp: boolean): URL {
  if (typeof raw !== "string" || !raw.trim()) {
    throw new Error(`The identity provider ${label} is missing.`);
  }
  let endpoint: URL;
  try {
    endpoint = new URL(raw);
  } catch {
    throw new Error(`The identity provider ${label} is invalid.`);
  }
  if (endpoint.username || endpoint.password) {
    throw new Error(`The identity provider ${label} is invalid.`);
  }
  const secure = endpoint.protocol === "https:";
  const local = allowHttp && endpoint.protocol === "http:" &&
    isLoopbackHostname(endpoint.hostname);
  if (!secure && !local) {
    throw new Error("The identity provider endpoints must use HTTPS.");
  }
  return endpoint;
}

async function discovery(): Promise<Discovery> {
  if (discoveryCache) return discoveryCache;
  const response = await fetch(`${issuer}/.well-known/openid-configuration`, {
    headers: { Accept: "application/json" },
  });
  if (!response.ok) {
    throw new Error("The identity provider configuration could not be loaded.");
  }
  let document: Partial<Discovery>;
  try {
    document = await response.json() as Partial<Discovery>;
  } catch {
    throw new Error("The identity provider configuration could not be read.");
  }
  if (
    typeof document.issuer !== "string" ||
    normalizeUrl(document.issuer) !== issuer
  ) {
    throw new Error("The identity provider configuration issuer does not match.");
  }
  const allowHttp = issuerAllowsHttp();
  const authorization = validatedEndpoint(
    document.authorization_endpoint,
    "authorization endpoint",
    allowHttp,
  );
  const token = validatedEndpoint(document.token_endpoint, "token endpoint", allowHttp);
  if (document.jwks_uri !== undefined) {
    validatedEndpoint(document.jwks_uri, "signing key endpoint", allowHttp);
  }
  if (document.end_session_endpoint !== undefined) {
    validatedEndpoint(document.end_session_endpoint, "logout endpoint", allowHttp);
  }
  if (oidcProvider === "cognito") {
    if (authorization.origin !== token.origin) {
      throw new Error(
        "The identity provider authorization and token endpoints do not share a managed login domain.",
      );
    }
    if (cognitoDomain && authorization.origin !== cognitoDomain) {
      throw new Error(
        "The identity provider configuration does not match the configured Cognito domain.",
      );
    }
  }
  discoveryCache = {
    issuer: document.issuer,
    authorization_endpoint: authorization.toString(),
    token_endpoint: token.toString(),
    jwks_uri: typeof document.jwks_uri === "string" ? document.jwks_uri : undefined,
    end_session_endpoint:
      typeof document.end_session_endpoint === "string"
        ? document.end_session_endpoint
        : undefined,
  };
  return discoveryCache;
}

function storeTokens(tokens: TokenResponse): void {
  sessionStorage.setItem(STORAGE.accessToken, tokens.access_token);
  if (tokens.id_token) sessionStorage.setItem(STORAGE.idToken, tokens.id_token);
  if (tokens.refresh_token) sessionStorage.setItem(STORAGE.refreshToken, tokens.refresh_token);
  const lifetime = typeof tokens.expires_in === "number" ? tokens.expires_in : 300;
  sessionStorage.setItem(STORAGE.expiresAt, String(Date.now() + lifetime * 1000));
}

function clearTransient(): void {
  sessionStorage.removeItem(STORAGE.state);
  sessionStorage.removeItem(STORAGE.verifier);
  sessionStorage.removeItem(STORAGE.nonce);
  sessionStorage.removeItem(STORAGE.returnTo);
}

export function clearSession(): void {
  Object.values(STORAGE).forEach((key) => sessionStorage.removeItem(key));
}

export function hasSession(): boolean {
  return Boolean(sessionStorage.getItem(STORAGE.accessToken));
}

function safeReturnTo(value: string | null): string | null {
  if (!value || !value.startsWith("/") || value.startsWith("//")) return null;
  // Reject control characters and backslashes, which some URL parsers treat as
  // path separators and could turn into a protocol-relative redirect.
  // eslint-disable-next-line no-control-regex -- the control-character check is the security control
  if (value.includes("\\") || /[\u0000-\u001f\u007f]/.test(value)) return null;
  try {
    const parsed = new URL(value, window.location.origin);
    if (parsed.origin !== window.location.origin) return null;
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return null;
  }
}

function cleanCallbackUrl(current: URL, destination: string): void {
  for (const key of ["code", "state", "error", "error_description", "session_state"]) {
    current.searchParams.delete(key);
  }
  window.history.replaceState({}, document.title, destination);
}

async function beginSignIn(identityProvider?: string): Promise<void> {
  if (!oidcConfigured) return;
  const provider = await discovery();
  const state = randomString(24);
  const verifier = randomString(48);
  const nonce = randomString(24);
  const challenge = await sha256(verifier);
  sessionStorage.setItem(STORAGE.state, state);
  sessionStorage.setItem(STORAGE.verifier, verifier);
  sessionStorage.setItem(STORAGE.nonce, nonce);
  sessionStorage.setItem(STORAGE.returnTo, window.location.pathname + window.location.search);
  const url = new URL(provider.authorization_endpoint);
  url.searchParams.set("response_type", "code");
  url.searchParams.set("client_id", clientId);
  url.searchParams.set("redirect_uri", redirectUri());
  url.searchParams.set("scope", scope);
  url.searchParams.set("state", state);
  url.searchParams.set("nonce", nonce);
  url.searchParams.set("code_challenge", challenge);
  url.searchParams.set("code_challenge_method", "S256");
  if (audience && oidcProvider === "generic") url.searchParams.set("audience", audience);
  if (identityProvider) url.searchParams.set("identity_provider", identityProvider);
  window.location.assign(url.toString());
}

export async function signIn(): Promise<void> {
  return beginSignIn();
}

export async function signInWithGoogle(): Promise<void> {
  if (!googleIdentityProvider) {
    throw new Error("Google sign-in is not configured.");
  }
  return beginSignIn(googleIdentityProvider);
}

interface Jwk {
  kty: string;
  kid?: string;
  use?: string;
  alg?: string;
  key_ops?: unknown;
  n?: string;
  e?: string;
  crv?: string;
  x?: string;
  y?: string;
}

interface JwksCacheEntry {
  keys: Jwk[];
  fetchedAt: number;
}

interface ParsedIdToken {
  header: Record<string, unknown>;
  claims: Record<string, unknown>;
  signingInput: Uint8Array<ArrayBuffer>;
  signature: Uint8Array<ArrayBuffer>;
}

const jwksCache = new Map<string, JwksCacheEntry>();
const jwksInflight = new Map<string, Promise<Jwk[]>>();
const jwksRotationRefreshAt = new Map<string, number>();

function invalidIdToken(): Error {
  return new Error("The sign-in response could not be verified. Sign in again.");
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isAllowedAlgorithm(value: unknown): value is IdTokenAlgorithm {
  return typeof value === "string" &&
    (ID_TOKEN_ALGORITHMS as readonly string[]).includes(value);
}

function base64UrlToBytes(value: string): Uint8Array<ArrayBuffer> {
  if (!value || !/^[A-Za-z0-9_-]+$/.test(value) || value.length % 4 === 1) {
    throw invalidIdToken();
  }
  const padded = value
    .replace(/-/g, "+")
    .replace(/_/g, "/")
    .padEnd(Math.ceil(value.length / 4) * 4, "=");
  let binary: string;
  try {
    binary = atob(padded);
  } catch {
    throw invalidIdToken();
  }
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  return bytes;
}

function decodeJsonObject(segment: string): Record<string, unknown> {
  let parsed: unknown;
  try {
    parsed = JSON.parse(
      new TextDecoder("utf-8", { fatal: true }).decode(base64UrlToBytes(segment)),
    ) as unknown;
  } catch {
    throw invalidIdToken();
  }
  if (!isRecord(parsed)) throw invalidIdToken();
  return parsed;
}

function parseIdToken(idToken: string): ParsedIdToken {
  if (!idToken || idToken.length > MAX_ID_TOKEN_LENGTH) throw invalidIdToken();
  const parts = idToken.split(".");
  // A JWS must have a non-empty header, payload and signature.  This rejects
  // unsigned tokens (alg=none) and tokens whose signature was stripped.
  if (parts.length !== 3 || !parts[0] || !parts[1] || !parts[2]) {
    throw invalidIdToken();
  }
  return {
    header: decodeJsonObject(parts[0]),
    claims: decodeJsonObject(parts[1]),
    signingInput: new TextEncoder().encode(`${parts[0]}.${parts[1]}`),
    signature: base64UrlToBytes(parts[2]),
  };
}

function isUsableJwk(value: unknown): value is Jwk {
  if (!isRecord(value)) return false;
  if (value.kty !== "RSA" && value.kty !== "EC") return false;
  if (value.use !== undefined && value.use !== "sig") return false;
  if (value.alg !== undefined && !isAllowedAlgorithm(value.alg)) return false;
  if (value.key_ops !== undefined) {
    if (
      !Array.isArray(value.key_ops) ||
      !value.key_ops.every((operation) => typeof operation === "string") ||
      !value.key_ops.includes("verify")
    ) {
      return false;
    }
  }
  if (value.kid !== undefined && (typeof value.kid !== "string" || !value.kid)) {
    return false;
  }
  return true;
}

function isCompatibleKey(key: Jwk, algorithm: IdTokenAlgorithm): boolean {
  if (key.alg !== undefined && key.alg !== algorithm) return false;
  if (algorithm === "RS256") return key.kty === "RSA";
  return key.kty === "EC" && key.crv === "P-256";
}

function selectSigningKey(
  keys: readonly Jwk[],
  keyId: string | null,
  algorithm: IdTokenAlgorithm,
): Jwk | null {
  const compatible = keys.filter((key) => isCompatibleKey(key, algorithm));
  if (keyId !== null) {
    return compatible.find((key) => key.kid === keyId) ?? null;
  }
  // Without a kid, a key is only unambiguous when exactly one compatible key
  // is published.  Cognito ID tokens always carry a kid.
  return compatible.length === 1 ? compatible[0] : null;
}

async function refreshJwks(jwksUri: string): Promise<Jwk[]> {
  const pending = jwksInflight.get(jwksUri);
  if (pending) return pending;
  const task = (async () => {
    try {
      const response = await fetch(jwksUri, { headers: { Accept: "application/json" } });
      if (!response.ok) {
        throw new Error("The identity provider signing keys could not be loaded.");
      }
      let document: unknown;
      try {
        document = await response.json() as unknown;
      } catch {
        throw new Error("The identity provider signing keys could not be read.");
      }
      const rawKeys = isRecord(document) ? document.keys : undefined;
      if (!Array.isArray(rawKeys) || rawKeys.length === 0) {
        throw new Error("The identity provider returned no signing keys.");
      }
      const keys = rawKeys.filter(isUsableJwk);
      if (keys.length === 0) {
        throw new Error("The identity provider returned no usable signing keys.");
      }
      jwksCache.set(jwksUri, { keys, fetchedAt: Date.now() });
      return keys;
    } catch (reason) {
      // Serve the last known good key set on a transient outage.  An unknown
      // kid is still rejected by the caller, so this fails closed for rotation.
      const cached = jwksCache.get(jwksUri);
      if (cached) return cached.keys;
      throw reason instanceof Error
        ? reason
        : new Error("The identity provider signing keys are unavailable.");
    } finally {
      jwksInflight.delete(jwksUri);
    }
  })();
  jwksInflight.set(jwksUri, task);
  return task;
}

async function signingKeyFor(
  jwksUri: string,
  keyId: string | null,
  algorithm: IdTokenAlgorithm,
): Promise<Jwk> {
  const now = Date.now();
  const cached = jwksCache.get(jwksUri);
  let keys = cached && now - cached.fetchedAt < JWKS_CACHE_TTL_MS
    ? cached.keys
    : await refreshJwks(jwksUri);
  let key = selectSigningKey(keys, keyId, algorithm);
  if (key) return key;
  // Unknown kid or an unsupported key type may mean key rotation.  Refetch at
  // most once per throttle interval so an attacker cannot force a fetch storm.
  const lastRefresh = jwksRotationRefreshAt.get(jwksUri) ?? 0;
  if (now - lastRefresh >= JWKS_ROTATION_REFRESH_MS) {
    jwksRotationRefreshAt.set(jwksUri, now);
    keys = await refreshJwks(jwksUri);
    key = selectSigningKey(keys, keyId, algorithm);
  }
  if (!key) throw invalidIdToken();
  return key;
}

function importParameters(algorithm: IdTokenAlgorithm): RsaHashedImportParams | EcKeyImportParams {
  return algorithm === "RS256"
    ? { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }
    : { name: "ECDSA", namedCurve: "P-256" };
}

async function importSigningKey(jwk: Jwk, algorithm: IdTokenAlgorithm): Promise<CryptoKey> {
  const keyData: JsonWebKey = algorithm === "RS256"
    ? { kty: "RSA", n: jwk.n, e: jwk.e }
    : { kty: "EC", crv: jwk.crv, x: jwk.x, y: jwk.y };
  try {
    return await crypto.subtle.importKey(
      "jwk",
      keyData,
      importParameters(algorithm),
      false,
      ["verify"],
    );
  } catch {
    throw invalidIdToken();
  }
}

async function signatureIsValid(
  jwk: Jwk,
  algorithm: IdTokenAlgorithm,
  signingInput: Uint8Array<ArrayBuffer>,
  signature: Uint8Array<ArrayBuffer>,
): Promise<boolean> {
  const key = await importSigningKey(jwk, algorithm);
  try {
    return await crypto.subtle.verify(
      algorithm === "RS256"
        ? { name: "RSASSA-PKCS1-v1_5" }
        : { name: "ECDSA", hash: "SHA-256" },
      key,
      signature,
      signingInput,
    );
  } catch {
    return false;
  }
}

function claimNumber(claims: Record<string, unknown>, name: string): number {
  const value = claims[name];
  if (typeof value !== "number" || !Number.isFinite(value)) throw invalidIdToken();
  return value;
}

async function validateIdToken(idToken: string, expectedNonce: string | null): Promise<void> {
  const parsed = parseIdToken(idToken);
  const algorithm = parsed.header.alg;
  if (!isAllowedAlgorithm(algorithm)) throw invalidIdToken();
  const rawKeyId = parsed.header.kid;
  if (rawKeyId !== undefined && (typeof rawKeyId !== "string" || !rawKeyId)) {
    throw invalidIdToken();
  }
  const keyId = typeof rawKeyId === "string" ? rawKeyId : null;
  // Cognito ID tokens always identify their signing key; a token without one
  // is ambiguous and is rejected rather than matched by position.
  if (oidcProvider === "cognito" && keyId === null) throw invalidIdToken();

  const provider = await discovery();
  const jwksUri = typeof provider.jwks_uri === "string" ? provider.jwks_uri.trim() : "";
  if (!jwksUri) {
    throw new Error("The identity provider does not publish signing keys.");
  }
  const jwk = await signingKeyFor(jwksUri, keyId, algorithm);
  if (!await signatureIsValid(jwk, algorithm, parsed.signingInput, parsed.signature)) {
    throw invalidIdToken();
  }

  // Only verified claims may be used from this point on.
  const claims = parsed.claims;
  if (expectedNonce !== null) {
    if (typeof claims.nonce !== "string" || claims.nonce !== expectedNonce) {
      throw invalidIdToken();
    }
  }
  if (typeof claims.iss !== "string" || normalizeUrl(claims.iss) !== issuer) {
    throw invalidIdToken();
  }
  const audienceClaim = claims.aud;
  const audiences = Array.isArray(audienceClaim) ? audienceClaim : [audienceClaim];
  if (
    !audiences.every((value) => typeof value === "string") ||
    !audiences.some((value) => value === clientId)
  ) {
    throw invalidIdToken();
  }
  // OIDC requires azp when the audience contains multiple values.
  if (Array.isArray(audienceClaim) && audienceClaim.length > 1) {
    if (typeof claims.azp !== "string" || claims.azp !== clientId) {
      throw invalidIdToken();
    }
  }
  if (claims.token_use !== undefined && claims.token_use !== "id") {
    throw invalidIdToken();
  }
  if (oidcProvider === "cognito" && claims.token_use !== "id") {
    throw invalidIdToken();
  }
  if (typeof claims.sub !== "string" || !claims.sub.trim()) {
    throw invalidIdToken();
  }

  const nowSeconds = Date.now() / 1000;
  const expiresAt = claimNumber(claims, "exp");
  if (expiresAt <= nowSeconds - ID_TOKEN_CLOCK_SKEW_SECONDS) throw invalidIdToken();
  const issuedAt = claimNumber(claims, "iat");
  if (issuedAt > nowSeconds + ID_TOKEN_CLOCK_SKEW_SECONDS) throw invalidIdToken();
  if (claims.nbf !== undefined) {
    const notBefore = claimNumber(claims, "nbf");
    if (notBefore > nowSeconds + ID_TOKEN_CLOCK_SKEW_SECONDS) throw invalidIdToken();
  }
}

export async function completeSignInIfNeeded(): Promise<boolean> {
  if (!oidcConfigured) return false;
  const current = new URL(window.location.href);
  const code = current.searchParams.get("code");
  const returnedState = current.searchParams.get("state");
  const returnedError = current.searchParams.get("error");
  if (!code && !returnedError) return false;
  const expectedState = sessionStorage.getItem(STORAGE.state);
  const verifier = sessionStorage.getItem(STORAGE.verifier);
  const expectedNonce = sessionStorage.getItem(STORAGE.nonce);
  if (returnedError) {
    // Only treat the error as belonging to this tab's sign-in when the state
    // matches.  Otherwise a crafted ?error= link could force a sign-out.
    if (!returnedState || !expectedState || returnedState !== expectedState) {
      cleanCallbackUrl(current, current.pathname);
      return false;
    }
    clearSession();
    cleanCallbackUrl(current, current.pathname);
    throw new Error("Sign-in was cancelled or rejected. Try again.");
  }
  if (
    !code ||
    !returnedState ||
    !expectedState ||
    returnedState !== expectedState ||
    !verifier ||
    !expectedNonce
  ) {
    // An invalid callback must not destroy an existing valid session.
    clearTransient();
    cleanCallbackUrl(current, current.pathname);
    throw new Error("The sign-in response could not be verified. Sign in again.");
  }
  try {
    const provider = await discovery();
    const body = new URLSearchParams({
      grant_type: "authorization_code",
      code,
      client_id: clientId,
      redirect_uri: redirectUri(),
      code_verifier: verifier,
    });
    const response = await fetch(provider.token_endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
      body,
    });
    if (!response.ok) {
      throw new Error("The identity provider rejected the sign-in response. Sign in again.");
    }
    const tokens = await response.json() as TokenResponse;
    if (
      !tokens ||
      typeof tokens.access_token !== "string" ||
      !tokens.access_token.trim()
    ) {
      throw new Error("The identity provider returned an invalid session. Sign in again.");
    }
    if (typeof tokens.id_token !== "string" || !tokens.id_token.trim()) {
      throw new Error("The identity provider returned an invalid session. Sign in again.");
    }
    await validateIdToken(tokens.id_token, expectedNonce);
    storeTokens(tokens);
  } catch (reason) {
    clearSession();
    cleanCallbackUrl(current, current.pathname);
    throw reason instanceof Error
      ? reason
      : new Error("Sign-in failed. Try again.");
  }
  const returnTo = safeReturnTo(sessionStorage.getItem(STORAGE.returnTo));
  clearTransient();
  cleanCallbackUrl(current, returnTo ?? current.pathname);
  return true;
}

async function refreshSession(): Promise<string | null> {
  const refreshToken = sessionStorage.getItem(STORAGE.refreshToken);
  if (!refreshToken) return null;
  try {
    const provider = await discovery();
    const response = await fetch(provider.token_endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
      body: new URLSearchParams({
        grant_type: "refresh_token",
        refresh_token: refreshToken,
        client_id: clientId,
      }),
    });
    if (!response.ok) {
      clearSession();
      return null;
    }
    const tokens = await response.json() as TokenResponse;
    if (
      typeof tokens.access_token !== "string" ||
      !tokens.access_token.trim()
    ) {
      clearSession();
      return null;
    }
    if (tokens.id_token !== undefined) {
      if (typeof tokens.id_token !== "string" || !tokens.id_token.trim()) {
        clearSession();
        return null;
      }
      // A refresh response does not carry a nonce, but any returned ID token
      // still has to be signed by the trusted issuer before it is stored.
      await validateIdToken(tokens.id_token, null);
    }
    storeTokens(tokens);
    return tokens.access_token;
  } catch {
    // Network, discovery or ID-token validation failures must not leave a
    // partially refreshed session (new access token, stale ID token, or an
    // expired token still marked as signed in).
    clearSession();
    return null;
  }
}

export async function authorizationHeader(): Promise<string | null> {
  if (!oidcConfigured) return null;
  const token = sessionStorage.getItem(STORAGE.accessToken);
  const expiresAt = Number(sessionStorage.getItem(STORAGE.expiresAt) || "0");
  if (token && expiresAt - 30_000 > Date.now()) return `Bearer ${token}`;
  if (!token && !sessionStorage.getItem(STORAGE.refreshToken)) return null;
  const refreshed = await refreshSession();
  return refreshed ? `Bearer ${refreshed}` : null;
}

async function cognitoLogoutUrl(): Promise<string | null> {
  let domain = cognitoDomain;
  if (!domain) {
    try {
      domain = new URL((await discovery()).authorization_endpoint).origin;
    } catch {
      return null;
    }
  }
  const url = new URL("/logout", domain);
  url.searchParams.set("client_id", clientId);
  url.searchParams.set("logout_uri", logoutUri());
  return url.toString();
}

export async function signOut(): Promise<void> {
  const idToken = sessionStorage.getItem(STORAGE.idToken);
  clearSession();
  if (!oidcConfigured) return;
  if (oidcProvider === "cognito") {
    const url = await cognitoLogoutUrl();
    window.location.assign(url ?? redirectUri());
    return;
  }
  try {
    const provider = await discovery();
    if (provider.end_session_endpoint) {
      const url = new URL(provider.end_session_endpoint);
      if (idToken) url.searchParams.set("id_token_hint", idToken);
      url.searchParams.set("post_logout_redirect_uri", redirectUri());
      window.location.assign(url.toString());
      return;
    }
  } catch {
    // Fall through to the local redirect when discovery is unavailable.
  }
  window.location.assign(redirectUri());
}
