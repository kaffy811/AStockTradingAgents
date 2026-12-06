# Expected local image ID sha256:df0f32c78660aaf36b68b0369ab81d385cbfdaa8daba0988111488e75165ea87; verify before building.
FROM tradingagents-frontend:staging-gemini-b416d091c4a8-amd64
ARG DEPLOYMENT_SHA
LABEL org.opencontainers.image.revision=$DEPLOYMENT_SHA
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY dist/ /usr/share/nginx/html/
