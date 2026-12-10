import assert from "node:assert/strict";
import { createHash, generateKeyPairSync, sign } from "node:crypto";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { transformWithEsbuild } from "vite";

const AUTH_ENTRY = fileURLToPath(new URL("../src/auth.ts", import.meta.url));

const COGNITO = {
  issuer: "https://cognito-idp.ap-southeast-2.amazonaws.com/ap-southeast-2_jlPxH5RSq",
  domain: "https://ap-southeast-2jlpxh5rsq.auth.ap-southeast-2.amazoncognito.com",
  clientId: "3b1b3oits55uhsri8d5eeonvc",
  redirectUri: "http://127.0.0.1:5173/",
  scope: "openid profile email",
};

const COGNITO_ENV = {
  VITE_OIDC_ISSUER: COGNITO.issuer,
  VITE_OIDC_CLIENT_ID: COGNITO.clientId,
  VITE_OIDC_REDIRECT_URI: COGNITO.redirectUri,
  VITE_OIDC_SCOPE: COGNITO.scope,
  VITE_OIDC_PROVIDER: "cognito",
  VITE_COGNITO_DOMAIN: COGNITO.domain,
  VITE_OIDC_LOGOUT_REDIRECT_URI: COGNITO.redirectUri,
};

const GENERIC_ENV = {
  VITE_OIDC_ISSUER: "https://idp.example.test",
  VITE_OIDC_CLIENT_ID: "spa-client",
  VITE_OIDC_REDIRECT_URI: "https://app.example.test/",
  VITE_OIDC_SCOPE: "openid profile email",
  VITE_OIDC_PROVIDER: "generic",
};

const JWKS_URL = `${COGNITO.issuer}/.well-known/jwks.json`;
const GENERIC_JWKS_URL = `${GENERIC_ENV.VITE_OIDC_ISSUER}/.well-known/jwks.json`;
const TOKEN_URL = `${COGNITO.domain}/oauth2/token`;

function rsaKeyPair(kid = "test-key") {
  const { privateKey, publicKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const jwk = {
    ...publicKey.export({ format: "jwk" }),
    kid,
    use: "sig",
    alg: "RS256",
  };
  return { privateKey, jwk, kid };
}

function ecKeyPair(kid = "ec-key") {
  const { privateKey, publicKey } = generateKeyPairSync("ec", { namedCurve: "P-256" });
  const jwk = {
    ...publicKey.export({ format: "jwk" }),
    kid,
    use: "sig",
    alg: "ES256",
  };
  return { privateKey, jwk, kid };
}

const TEST_KEY = rsaKeyPair();
const ROTATED_KEY = rsaKeyPair("rotated-key");
const ATTACKER_KEY = rsaKeyPair();
const EC_KEY = ecKeyPair();

let moduleCounter = 0;
let activeStorage = null;
let assigned = [];
let replaced = null;
let locationRef = null;

function createStorage() {
  const values = new Map();
  return {
    getItem(key) {
      return values.has(key) ? values.get(key) : null;
    },
    setItem(key, value) {
      values.set(key, String(value));
    },
    removeItem(key) {
      values.delete(key);
    },
    clear() {
      values.clear();
    },
    key(index) {
      return [...values.keys()][index] ?? null;
    },
    get length() {
      return values.size;
    },
  };
}

function installBrowser(href) {
  const parsed = new URL(href);
  const location = {
    href,
    origin: parsed.origin,
    pathname: parsed.pathname,
    search: parsed.search,
    assign(url) {
      assigned.push(url);
    },
  };
  locationRef = location;
  globalThis.window = {
    location,
    history: {
      replaceState(_state, _title, url) {
        replaced = url;
        const next = new URL(url, parsed.origin);
        location.href = next.href;
        location.pathname = next.pathname;
        location.search = next.search;
      },
    },
  };
  globalThis.document = { title: "SkillBridge AI" };
}

function navigate(href) {
  const parsed = new URL(href);
  locationRef.href = href;
  locationRef.origin = parsed.origin;
  locationRef.pathname = parsed.pathname;
  locationRef.search = parsed.search;
  globalThis.window.location = locationRef;
}

function prepare(env, href = env.VITE_OIDC_REDIRECT_URI) {
  activeStorage = createStorage();
  globalThis.sessionStorage = activeStorage;
  assigned = [];
  replaced = null;
  installBrowser(href);
}

async function loadAuth(envValues) {
  const source = await readFile(AUTH_ENTRY, "utf8");
  const result = await transformWithEsbuild(source, AUTH_ENTRY, {
    loader: "ts",
    format: "esm",
    target: "es2022",
    define: {
      "import.meta.env": JSON.stringify(envValues),
    },
  });
  const url = `data:text/javascript;base64,${Buffer.from(result.code).toString("base64")}#${moduleCounter++}`;
  return import(url);
}

function installFetch(routes) {
  const calls = [];
  globalThis.fetch = async (input, init = {}) => {
    const url = typeof input === "string" ? input : input.url;
    const body = init.body instanceof URLSearchParams ? init.body.toString() : init.body ?? null;
    calls.push({ url, init, body });
    const route = routes(url, init);
    if (!route) throw new Error(`Unexpected fetch: ${url}`);
    return new Response(JSON.stringify(route.body ?? {}), {
      status: route.status ?? 200,
      headers: { "Content-Type": "application/json" },
    });
  };
  return calls;
}

function discoveryDocument(issuer, authorizationEndpoint, tokenEndpoint, extra = {}) {
  return {
    issuer,
    authorization_endpoint: authorizationEndpoint,
    token_endpoint: tokenEndpoint,
    jwks_uri: `${issuer}/.well-known/jwks.json`,
    ...extra,
  };
}

function cognitoDiscovery(extra = {}) {
  return discoveryDocument(
    COGNITO.issuer,
    `${COGNITO.domain}/oauth2/authorize`,
    `${COGNITO.domain}/oauth2/token`,
    extra,
  );
}

function genericDiscovery(extra = {}) {
  return discoveryDocument(
    GENERIC_ENV.VITE_OIDC_ISSUER,
    `${GENERIC_ENV.VITE_OIDC_ISSUER}/authorize`,
    `${GENERIC_ENV.VITE_OIDC_ISSUER}/token`,
    extra,
  );
}

function s256(value) {
  return createHash("sha256").update(value).digest("base64url");
}

function idToken(claims, options = {}) {
  const {
    privateKey = TEST_KEY.privateKey,
    kid = TEST_KEY.kid,
    alg = "RS256",
    signature = undefined,
    header = {},
  } = options;
  const headerValue = {
    alg,
    typ: "JWT",
    ...(kid === null ? {} : { kid }),
    ...header,
  };
  const encodedHeader = Buffer.from(JSON.stringify(headerValue)).toString("base64url");
  const encodedPayload = Buffer.from(JSON.stringify(claims)).toString("base64url");
  const signingInput = `${encodedHeader}.${encodedPayload}`;
  if (signature !== undefined) {
    return signature === "" ? `${signingInput}.` : `${signingInput}.${signature}`;
  }
  const data = Buffer.from(signingInput);
  const signed = alg === "ES256"
    ? sign("sha256", data, { key: privateKey, dsaEncoding: "ieee-p1363" })
    : sign("RSA-SHA256", data, privateKey);
  return `${signingInput}.${Buffer.from(signed).toString("base64url")}`;
}

function validIdClaims(nonce, overrides = {}) {
  const now = Math.floor(Date.now() / 1000);
  return {
    sub: "user-1",
    iss: COGNITO.issuer,
    aud: COGNITO.clientId,
    iat: now,
    exp: now + 300,
    token_use: "id",
    nonce,
    ...overrides,
  };
}

function validGenericClaims(nonce, overrides = {}) {
  const now = Math.floor(Date.now() / 1000);
  return {
    sub: "user-1",
    iss: GENERIC_ENV.VITE_OIDC_ISSUER,
    aud: GENERIC_ENV.VITE_OIDC_CLIENT_ID,
    iat: now,
    exp: now + 300,
    nonce,
    ...overrides,
  };
}

function jwks(keys = [TEST_KEY.jwk]) {
  return { keys };
}

async function beginSignIn(env = COGNITO_ENV, action = "signIn") {
  const auth = await loadAuth(env);
  prepare(env);
  installFetch((url) => {
    if (url === `${COGNITO.issuer}/.well-known/openid-configuration`) {
      return { body: cognitoDiscovery() };
    }
    return null;
  });
  await auth[action]();
  return { auth, authorization: new URL(assigned[0]) };
}

async function completeCallback(
  makeToken,
  { keys = [TEST_KEY.jwk], jwksStatus = 200 } = {},
) {
  const { auth } = await beginSignIn();
  const state = activeStorage.getItem("skillbridge.oidc_state");
  const nonce = activeStorage.getItem("skillbridge.oidc_nonce");
  navigate(`${COGNITO.redirectUri}?code=auth-code&state=${encodeURIComponent(state)}`);
  const calls = installFetch((url) => {
    if (url === JWKS_URL) return { status: jwksStatus, body: { keys } };
    if (url === TOKEN_URL) {
      return {
        body: {
          access_token: "access-token",
          id_token: makeToken(nonce),
          refresh_token: "refresh-token",
          expires_in: 3600,
        },
      };
    }
    return null;
  });
  return { auth, calls };
}

test("Cognito sign-in generates state, nonce, and an S256 PKCE challenge", async () => {
  const { auth, authorization } = await beginSignIn();
  const state = activeStorage.getItem("skillbridge.oidc_state");
  const verifier = activeStorage.getItem("skillbridge.oidc_verifier");
  const nonce = activeStorage.getItem("skillbridge.oidc_nonce");

  assert.equal(auth.oidcProvider, "cognito");
  assert.ok(state);
  assert.ok(nonce);
  assert.ok(verifier);
  assert.ok(verifier.length >= 43 && verifier.length <= 128);
  assert.equal(authorization.searchParams.get("response_type"), "code");
  assert.equal(authorization.searchParams.get("client_id"), COGNITO.clientId);
  assert.equal(authorization.searchParams.get("redirect_uri"), COGNITO.redirectUri);
  assert.equal(authorization.searchParams.get("scope"), COGNITO.scope);
  assert.equal(authorization.searchParams.get("state"), state);
  assert.equal(authorization.searchParams.get("nonce"), nonce);
  assert.equal(authorization.searchParams.get("code_challenge_method"), "S256");
  assert.equal(authorization.searchParams.get("code_challenge"), s256(verifier));
  assert.equal(authorization.searchParams.get("identity_provider"), null);
});

test("Google sign-in adds identity_provider=Google", async () => {
  const { authorization } = await beginSignIn(COGNITO_ENV, "signInWithGoogle");

  assert.equal(authorization.searchParams.get("identity_provider"), "Google");
  assert.equal(authorization.searchParams.get("response_type"), "code");
});

test("a valid callback verifies state, nonce and signature, exchanges the code, and cleans up", async () => {
  const { auth } = await beginSignIn();
  const verifier = activeStorage.getItem("skillbridge.oidc_verifier");
  const state = activeStorage.getItem("skillbridge.oidc_state");
  const nonce = activeStorage.getItem("skillbridge.oidc_nonce");
  const expectedIdToken = idToken(validIdClaims(nonce, { sub: "cognito-user" }));

  navigate(`${COGNITO.redirectUri}?code=auth-code&state=${encodeURIComponent(state)}`);
  const calls = installFetch((url) => {
    if (url === JWKS_URL) return { body: jwks() };
    if (url === TOKEN_URL) {
      return {
        body: {
          access_token: "access-token",
          id_token: expectedIdToken,
          refresh_token: "refresh-token",
          expires_in: 3600,
        },
      };
    }
    return null;
  });

  assert.equal(await auth.completeSignInIfNeeded(), true);
  assert.equal(activeStorage.getItem("skillbridge.access_token"), "access-token");
  assert.equal(activeStorage.getItem("skillbridge.id_token"), expectedIdToken);
  assert.equal(activeStorage.getItem("skillbridge.refresh_token"), "refresh-token");
  assert.equal(activeStorage.getItem("skillbridge.oidc_state"), null);
  assert.equal(activeStorage.getItem("skillbridge.oidc_verifier"), null);
  assert.equal(activeStorage.getItem("skillbridge.oidc_nonce"), null);
  assert.equal(activeStorage.getItem("skillbridge.return_to"), null);
  assert.equal(replaced, "/");
  assert.equal(auth.hasSession(), true);

  const tokenCall = calls.find((call) => call.url === `${COGNITO.domain}/oauth2/token`);
  assert.ok(tokenCall);
  assert.equal(tokenCall.init.method, "POST");
  const body = new URLSearchParams(tokenCall.body);
  assert.equal(body.get("grant_type"), "authorization_code");
  assert.equal(body.get("code"), "auth-code");
  assert.equal(body.get("client_id"), COGNITO.clientId);
  assert.equal(body.get("redirect_uri"), COGNITO.redirectUri);
  assert.equal(body.get("code_verifier"), verifier);
});

test("an invalid state is rejected without exchanging the code", async () => {
  const { auth } = await beginSignIn();
  navigate(`${COGNITO.redirectUri}?code=auth-code&state=wrong-state`);
  const calls = installFetch(() => null);

  await assert.rejects(auth.completeSignInIfNeeded(), /could not be verified/);
  assert.equal(calls.length, 0);
  assert.equal(activeStorage.getItem("skillbridge.access_token"), null);
  assert.equal(activeStorage.getItem("skillbridge.oidc_state"), null);
  assert.equal(activeStorage.getItem("skillbridge.oidc_nonce"), null);
});

test("a crafted OAuth error callback does not clear an existing session", async () => {
  const { auth } = await beginSignIn();
  activeStorage.setItem("skillbridge.access_token", "existing-token");
  activeStorage.setItem("skillbridge.refresh_token", "existing-refresh");
  navigate(`${COGNITO.redirectUri}?error=access_denied`);
  const calls = installFetch(() => null);

  assert.equal(await auth.completeSignInIfNeeded(), false);
  assert.equal(activeStorage.getItem("skillbridge.access_token"), "existing-token");
  assert.equal(activeStorage.getItem("skillbridge.refresh_token"), "existing-refresh");
  assert.equal(calls.length, 0);
});

test("an invalid state does not clear an existing session", async () => {
  const { auth } = await beginSignIn();
  activeStorage.setItem("skillbridge.access_token", "existing-token");
  navigate(`${COGNITO.redirectUri}?code=auth-code&state=wrong-state`);
  installFetch(() => null);

  await assert.rejects(auth.completeSignInIfNeeded(), /could not be verified/);
  assert.equal(activeStorage.getItem("skillbridge.access_token"), "existing-token");
  assert.equal(activeStorage.getItem("skillbridge.oidc_state"), null);
  assert.equal(activeStorage.getItem("skillbridge.oidc_nonce"), null);
});

test("an ID token with the wrong nonce is rejected", async () => {
  const { auth } = await beginSignIn();
  const state = activeStorage.getItem("skillbridge.oidc_state");
  navigate(`${COGNITO.redirectUri}?code=auth-code&state=${encodeURIComponent(state)}`);
  installFetch((url) => {
    if (url === JWKS_URL) return { body: jwks() };
    if (url === TOKEN_URL) {
      return {
        body: {
          access_token: "access-token",
          id_token: idToken(validIdClaims("not-the-expected-nonce")),
        },
      };
    }
    return null;
  });

  await assert.rejects(auth.completeSignInIfNeeded(), /could not be verified/);
  assert.equal(activeStorage.getItem("skillbridge.access_token"), null);
  assert.equal(activeStorage.getItem("skillbridge.id_token"), null);
  assert.equal(activeStorage.getItem("skillbridge.oidc_state"), null);
  assert.equal(activeStorage.getItem("skillbridge.oidc_nonce"), null);
});

test("an ID token signed by an untrusted key is rejected", async () => {
  const { auth } = await completeCallback((nonce) =>
    idToken(validIdClaims(nonce), { privateKey: ATTACKER_KEY.privateKey })
  );

  await assert.rejects(auth.completeSignInIfNeeded(), /could not be verified/);
  assert.equal(activeStorage.getItem("skillbridge.access_token"), null);
  assert.equal(activeStorage.getItem("skillbridge.id_token"), null);
  assert.equal(auth.hasSession(), false);
});

test("an ID token whose kid is not published is rejected", async () => {
  const { auth } = await completeCallback((nonce) =>
    idToken(validIdClaims(nonce), {
      privateKey: ROTATED_KEY.privateKey,
      kid: "not-published",
    })
  );

  await assert.rejects(auth.completeSignInIfNeeded(), /could not be verified/);
  assert.equal(activeStorage.getItem("skillbridge.access_token"), null);
});

test("unsigned and non-allowlisted algorithms are rejected", async () => {
  for (const options of [
    { alg: "none", signature: "" },
    { alg: "HS256", signature: "c2lnbmF0dXJl" },
    { alg: "RS512", signature: "c2lnbmF0dXJl" },
  ]) {
    const { auth } = await completeCallback((nonce) =>
      idToken(validIdClaims(nonce), options)
    );

    await assert.rejects(auth.completeSignInIfNeeded(), /could not be verified/);
    assert.equal(activeStorage.getItem("skillbridge.access_token"), null);
  }
});

test("an ID token with a stripped signature is rejected", async () => {
  const { auth } = await completeCallback((nonce) =>
    idToken(validIdClaims(nonce), { alg: "RS256", signature: "" })
  );

  await assert.rejects(auth.completeSignInIfNeeded(), /could not be verified/);
  assert.equal(activeStorage.getItem("skillbridge.access_token"), null);
});

test("an expired ID token is rejected even with a valid signature", async () => {
  const { auth } = await completeCallback((nonce) =>
    idToken(validIdClaims(nonce, { exp: Math.floor(Date.now() / 1000) - 120 }))
  );

  await assert.rejects(auth.completeSignInIfNeeded(), /could not be verified/);
  assert.equal(activeStorage.getItem("skillbridge.access_token"), null);
});

test("an ID token from the wrong issuer is rejected", async () => {
  const { auth } = await completeCallback((nonce) =>
    idToken(validIdClaims(nonce, { iss: "https://attacker.example.test" }))
  );

  await assert.rejects(auth.completeSignInIfNeeded(), /could not be verified/);
  assert.equal(activeStorage.getItem("skillbridge.access_token"), null);
});

test("an ID token for the wrong audience is rejected", async () => {
  const { auth } = await completeCallback((nonce) =>
    idToken(validIdClaims(nonce, { aud: "another-client" }))
  );

  await assert.rejects(auth.completeSignInIfNeeded(), /could not be verified/);
  assert.equal(activeStorage.getItem("skillbridge.access_token"), null);
});

test("multiple audiences require a matching azp", async () => {
  const { auth } = await completeCallback((nonce) =>
    idToken(validIdClaims(nonce, { aud: [COGNITO.clientId, "another-client"] }))
  );

  await assert.rejects(auth.completeSignInIfNeeded(), /could not be verified/);
  assert.equal(activeStorage.getItem("skillbridge.access_token"), null);
});

test("a JWKS retrieval failure rejects a signed ID token", async () => {
  const { auth } = await completeCallback(
    (nonce) => idToken(validIdClaims(nonce)),
    { jwksStatus: 503 },
  );

  await assert.rejects(auth.completeSignInIfNeeded(), /signing keys/);
  assert.equal(activeStorage.getItem("skillbridge.access_token"), null);
  assert.equal(auth.hasSession(), false);
});

test("JWKS key rotation is followed while cached keys remain usable", async () => {
  const auth = await loadAuth(COGNITO_ENV);
  prepare(COGNITO_ENV);
  const keys = [TEST_KEY.jwk];
  const pendingTokens = [];
  const jwksCalls = [];
  installFetch((url) => {
    if (url === `${COGNITO.issuer}/.well-known/openid-configuration`) {
      return { body: cognitoDiscovery() };
    }
    if (url === JWKS_URL) {
      jwksCalls.push(1);
      return { body: { keys } };
    }
    if (url === TOKEN_URL) {
      return {
        body: {
          access_token: `access-${pendingTokens.length}`,
          id_token: pendingTokens.shift(),
          expires_in: 3600,
        },
      };
    }
    return null;
  });

  await auth.signIn();
  let state = activeStorage.getItem("skillbridge.oidc_state");
  let nonce = activeStorage.getItem("skillbridge.oidc_nonce");
  pendingTokens.push(idToken(validIdClaims(nonce)));
  navigate(`${COGNITO.redirectUri}?code=code-1&state=${encodeURIComponent(state)}`);
  assert.equal(await auth.completeSignInIfNeeded(), true);
  assert.equal(jwksCalls.length, 1);

  // Publish a second key and sign the next token with it.
  keys.push(ROTATED_KEY.jwk);
  await auth.signIn();
  state = activeStorage.getItem("skillbridge.oidc_state");
  nonce = activeStorage.getItem("skillbridge.oidc_nonce");
  pendingTokens.push(
    idToken(validIdClaims(nonce), {
      privateKey: ROTATED_KEY.privateKey,
      kid: ROTATED_KEY.kid,
    }),
  );
  navigate(`${COGNITO.redirectUri}?code=code-2&state=${encodeURIComponent(state)}`);

  assert.equal(await auth.completeSignInIfNeeded(), true);
  assert.equal(jwksCalls.length, 2);
});

test("generic OIDC ID tokens are verified with RS256 and ES256 keys", async () => {
  for (const [material, alg] of [
    [TEST_KEY, "RS256"],
    [EC_KEY, "ES256"],
  ]) {
    const auth = await loadAuth(GENERIC_ENV);
    prepare(GENERIC_ENV);
    installFetch((url) => {
      if (url === `${GENERIC_ENV.VITE_OIDC_ISSUER}/.well-known/openid-configuration`) {
        return { body: genericDiscovery() };
      }
      return null;
    });
    await auth.signIn();
    const state = activeStorage.getItem("skillbridge.oidc_state");
    const nonce = activeStorage.getItem("skillbridge.oidc_nonce");
    navigate(
      `${GENERIC_ENV.VITE_OIDC_REDIRECT_URI}?code=auth-code&state=${encodeURIComponent(state)}`,
    );
    installFetch((url) => {
      if (url === GENERIC_JWKS_URL) return { body: { keys: [material.jwk] } };
      if (url === `${GENERIC_ENV.VITE_OIDC_ISSUER}/token`) {
        return {
          body: {
            access_token: "access-token",
            id_token: idToken(validGenericClaims(nonce), {
              privateKey: material.privateKey,
              kid: material.kid,
              alg,
            }),
            expires_in: 3600,
          },
        };
      }
      return null;
    });

    assert.equal(await auth.completeSignInIfNeeded(), true);
    assert.equal(activeStorage.getItem("skillbridge.access_token"), "access-token");
  }
});

test("a token exchange failure clears the temporary authentication state", async () => {
  const { auth } = await beginSignIn();
  const state = activeStorage.getItem("skillbridge.oidc_state");
  navigate(`${COGNITO.redirectUri}?code=auth-code&state=${encodeURIComponent(state)}`);
  installFetch((url) => {
    if (url === `${COGNITO.domain}/oauth2/token`) {
      return { status: 400, body: { error: "invalid_grant" } };
    }
    return null;
  });

  await assert.rejects(auth.completeSignInIfNeeded(), /rejected the sign-in response/);
  assert.equal(activeStorage.getItem("skillbridge.access_token"), null);
  assert.equal(activeStorage.getItem("skillbridge.oidc_state"), null);
  assert.equal(activeStorage.getItem("skillbridge.oidc_verifier"), null);
  assert.equal(activeStorage.getItem("skillbridge.oidc_nonce"), null);
});

test("a discovery document with a mismatched issuer is rejected", async () => {
  const auth = await loadAuth(COGNITO_ENV);
  prepare(COGNITO_ENV);
  installFetch(() => ({
    body: {
      ...cognitoDiscovery(),
      issuer: "https://attacker.example.test",
    },
  }));

  await assert.rejects(auth.signIn(), /issuer does not match/);
  assert.equal(assigned.length, 0);
});

test("Cognito endpoints from a different managed domain are rejected", async () => {
  const auth = await loadAuth(COGNITO_ENV);
  prepare(COGNITO_ENV);
  installFetch((url) => {
    if (url === `${COGNITO.issuer}/.well-known/openid-configuration`) {
      return {
        body: cognitoDiscovery({
          authorization_endpoint: "https://different.auth.ap-southeast-2.amazoncognito.com/oauth2/authorize",
          token_endpoint: "https://different.auth.ap-southeast-2.amazoncognito.com/oauth2/token",
        }),
      };
    }
    return null;
  });

  await assert.rejects(auth.signIn(), /Cognito domain/);
  assert.equal(assigned.length, 0);
});

test("Cognito sign-out uses client_id and logout_uri on the managed login domain", async () => {
  const auth = await loadAuth(COGNITO_ENV);
  prepare(COGNITO_ENV);
  activeStorage.setItem("skillbridge.access_token", "access-token");
  activeStorage.setItem("skillbridge.id_token", "id-token");

  await auth.signOut();

  assert.equal(assigned.length, 1);
  const url = new URL(assigned[0]);
  assert.equal(`${url.origin}${url.pathname}`, `${COGNITO.domain}/logout`);
  assert.equal(url.searchParams.get("client_id"), COGNITO.clientId);
  assert.equal(url.searchParams.get("logout_uri"), COGNITO.redirectUri);
  assert.equal(url.searchParams.get("id_token_hint"), null);
  assert.equal(url.searchParams.get("post_logout_redirect_uri"), null);
  assert.equal(activeStorage.getItem("skillbridge.access_token"), null);
  assert.equal(activeStorage.getItem("skillbridge.id_token"), null);
});

test("generic OIDC sign-out keeps id_token_hint and post_logout_redirect_uri", async () => {
  const auth = await loadAuth(GENERIC_ENV);
  prepare(GENERIC_ENV);
  activeStorage.setItem("skillbridge.id_token", "generic-id-token");
  installFetch((url) => {
    if (url === `${GENERIC_ENV.VITE_OIDC_ISSUER}/.well-known/openid-configuration`) {
      return {
        body: genericDiscovery({
          end_session_endpoint: `${GENERIC_ENV.VITE_OIDC_ISSUER}/logout`,
        }),
      };
    }
    return null;
  });

  await auth.signOut();

  assert.equal(assigned.length, 1);
  const url = new URL(assigned[0]);
  assert.equal(`${url.origin}${url.pathname}`, `${GENERIC_ENV.VITE_OIDC_ISSUER}/logout`);
  assert.equal(url.searchParams.get("id_token_hint"), "generic-id-token");
  assert.equal(
    url.searchParams.get("post_logout_redirect_uri"),
    GENERIC_ENV.VITE_OIDC_REDIRECT_URI,
  );
  assert.equal(url.searchParams.get("client_id"), null);
  assert.equal(url.searchParams.get("logout_uri"), null);
});
