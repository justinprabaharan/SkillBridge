FROM node:22-alpine AS build
WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

COPY tsconfig.json vite.config.ts index.html ./
COPY src ./src

# OIDC values and the API base are public client configuration, never secrets.
# Leave VITE_API_BASE_URL empty to use same-origin /api routing through the edge
# proxy; set it to an absolute HTTPS origin only when the SPA is served from a
# different host (for example S3 + CloudFront).
ARG VITE_API_BASE_URL=
ARG VITE_OIDC_ISSUER=
ARG VITE_OIDC_CLIENT_ID=
ARG VITE_OIDC_REDIRECT_URI=
ARG VITE_OIDC_SCOPE=
ARG VITE_OIDC_AUDIENCE=
ARG VITE_OIDC_PROVIDER=
ARG VITE_COGNITO_DOMAIN=
ARG VITE_OIDC_LOGOUT_REDIRECT_URI=
ARG VITE_OIDC_GOOGLE_IDP=
ARG VITE_DEV_IDENTITY=
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL \
    VITE_OIDC_ISSUER=$VITE_OIDC_ISSUER \
    VITE_OIDC_CLIENT_ID=$VITE_OIDC_CLIENT_ID \
    VITE_OIDC_REDIRECT_URI=$VITE_OIDC_REDIRECT_URI \
    VITE_OIDC_SCOPE=$VITE_OIDC_SCOPE \
    VITE_OIDC_AUDIENCE=$VITE_OIDC_AUDIENCE \
    VITE_OIDC_PROVIDER=$VITE_OIDC_PROVIDER \
    VITE_COGNITO_DOMAIN=$VITE_COGNITO_DOMAIN \
    VITE_OIDC_LOGOUT_REDIRECT_URI=$VITE_OIDC_LOGOUT_REDIRECT_URI \
    VITE_OIDC_GOOGLE_IDP=$VITE_OIDC_GOOGLE_IDP \
    VITE_DEV_IDENTITY=$VITE_DEV_IDENTITY
RUN npm run build


# The unprivileged image runs the Nginx master and workers as UID 101 and listens
# on 8080, so the container never needs root or a privileged port.
FROM nginxinc/nginx-unprivileged:1.27-alpine AS runtime

# Public build-time values are reused to let the CSP name exactly the API and
# OIDC origins the browser is allowed to contact.  No secret is involved.
ARG VITE_API_BASE_URL=
ARG VITE_OIDC_ISSUER=
ARG VITE_COGNITO_DOMAIN=
COPY nginx.conf /etc/nginx/conf.d/default.conf
USER root
RUN api_origin=$(printf '%s' "$VITE_API_BASE_URL" | sed -nE 's#^(https?://[^/]+).*#\1#p'); \
    oidc_issuer_origin=$(printf '%s' "$VITE_OIDC_ISSUER" | sed -nE 's#^(https://[^/]+).*#\1#p'); \
    oidc_domain_origin=$(printf '%s' "$VITE_COGNITO_DOMAIN" | sed -nE 's#^(https://[^/]+).*#\1#p'); \
    if [ "$oidc_issuer_origin" = "$oidc_domain_origin" ]; then oidc_domain_origin=""; fi; \
    sed -i "s|__API_CONNECT_SRC__|$api_origin|; s|__OIDC_CONNECT_SRC__|$oidc_issuer_origin $oidc_domain_origin|" /etc/nginx/conf.d/default.conf
USER 101

COPY --from=build --chown=101:101 /app/dist /usr/share/nginx/html
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:8080/ || exit 1
