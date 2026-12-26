{{- define "dpe.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 40 | trimSuffix "-" -}}
{{- end -}}

{{- define "dpe.fullname" -}}
{{- if contains .Chart.Name .Release.Name -}}
{{- .Release.Name | trunc 40 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 40 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{- define "dpe.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" }}
app.kubernetes.io/name: {{ include "dpe.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: dpe
{{- end -}}

{{/* Selector labels for one component: call with (dict "ctx" . "component" "api") */}}
{{- define "dpe.selector" -}}
app.kubernetes.io/name: {{ include "dpe.name" .ctx }}
app.kubernetes.io/instance: {{ .ctx.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}

{{/* Image reference: call with (dict "ctx" . "image" .Values.images.api) */}}
{{- define "dpe.image" -}}
{{- $tag := default .ctx.Chart.AppVersion .ctx.Values.images.tag -}}
{{- if .ctx.Values.images.registry -}}
{{- printf "%s/%s:%s" (trimSuffix "/" .ctx.Values.images.registry) .image $tag -}}
{{- else -}}
{{- printf "%s:%s" .image $tag -}}
{{- end -}}
{{- end -}}

{{- define "dpe.serviceAccountName" -}}
{{- if .Values.serviceAccount.create -}}
{{- default (include "dpe.fullname" .) .Values.serviceAccount.name -}}
{{- else -}}
{{- default "default" .Values.serviceAccount.name -}}
{{- end -}}
{{- end -}}

{{/* Pod security context for the restricted Pod Security Standard. */}}
{{- define "dpe.podSecurityContext" -}}
runAsNonRoot: true
runAsUser: {{ .uid }}
runAsGroup: {{ .uid }}
fsGroup: {{ .uid }}
seccompProfile:
  type: RuntimeDefault
{{- end -}}

{{- define "dpe.containerSecurityContext" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
runAsNonRoot: true
capabilities:
  drop: ["ALL"]
{{- end -}}

{{/* Settings shared by every Python container. The database URL comes from a Secret reference only. */}}
{{- define "dpe.env" -}}
- name: DPE_DATABASE_URL
  valueFrom:
    secretKeyRef:
      name: {{ required "database.existingSecret must name a Secret holding the PostgreSQL URL" .Values.database.existingSecret }}
      key: {{ .Values.database.key }}
- name: DPE_OBSERVABILITY_BACKEND
  value: {{ .Values.observabilityBackend | quote }}
- name: DPE_DEV_MODE
  value: "false"
{{- if .Values.trustedProxies }}
- name: DPE_TRUSTED_PROXIES
  value: {{ .Values.trustedProxies | quote }}
{{- end }}
{{- $si := .Values.signIn }}
{{- if $si.issuer }}
- name: DPE_AUTH_ISSUER
  value: {{ $si.issuer | quote }}
{{- end }}
{{- if $si.secretBackend }}
- name: DPE_AUTH_SECRET_BACKEND
  value: {{ $si.secretBackend | quote }}
{{- end }}
{{- if eq (toString $si.secretBackend) "local-file" }}
- name: DPE_AUTH_SECRETS_DIR
  value: /var/lib/dpe/auth/secrets
{{- end }}
{{- if $si.signingKeyRef }}
- name: DPE_AUTH_SIGNING_KEY_REF
  value: {{ $si.signingKeyRef | quote }}
{{- end }}
{{- range $name, $key := dict "DPE_AUTH_ACCESS_TTL_SECONDS" "accessTtlSeconds" "DPE_AUTH_REFRESH_TTL_SECONDS" "refreshTtlSeconds" "DPE_AUTH_KEY_OVERLAP_SECONDS" "keyOverlapSeconds" "DPE_AUTH_FETCH_DEADLINE_SECONDS" "fetchDeadlineSeconds" "DPE_AUTH_SESSION_CACHE_SECONDS" "sessionCacheSeconds" }}
{{- $v := index $si $key }}
{{- if $v }}
- name: {{ $name }}
  value: {{ $v | quote }}
{{- end }}
{{- end }}
{{- if $si.bootstrap.adminSecretRef }}
- name: DPE_BOOTSTRAP_ADMIN_SECRET_REF
  value: {{ $si.bootstrap.adminSecretRef | quote }}
{{- end }}
{{- if $si.bootstrap.platformSecretRef }}
- name: DPE_BOOTSTRAP_PLATFORM_SECRET_REF
  value: {{ $si.bootstrap.platformSecretRef | quote }}
{{- end }}
{{- $bootDir := $si.bootstrap.dir }}
{{- if and (not $bootDir) $si.storage.existingClaim (not $si.bootstrap.adminSecretRef) (not $si.bootstrap.platformSecretRef) }}
{{- $bootDir = "/var/lib/dpe/auth/bootstrap" }}
{{- end }}
{{- if $bootDir }}
- name: DPE_BOOTSTRAP_DIR
  value: {{ $bootDir | quote }}
{{- end }}
{{- if .Values.nightShift.enabled }}
- name: DPE_NIGHTSHIFT_ENABLED
  value: "true"
- name: DPE_NIGHTSHIFT_TICK_SECONDS
  value: {{ .Values.nightShift.tickSeconds | quote }}
{{- end }}
- name: DPE_SERVICENOW_ALLOWED_HOSTS
  value: {{ .Values.servicenowAllowedHosts | quote }}
- name: DPE_ELASTICSEARCH_MODE
  value: {{ ternary "bundled" "external" (eq (include "dpe.elastic.bundled" .) "true") | quote }}
{{- $esUrl := ternary (include "dpe.elastic.url" .) .Values.elasticsearch.external.url (eq (include "dpe.elastic.bundled" .) "true") }}
{{- if $esUrl }}
- name: DPE_ELASTICSEARCH_URL
  value: {{ $esUrl | quote }}
{{- end }}
{{- $kbUrl := ternary (include "dpe.elastic.kibanaUrl" .) .Values.elasticsearch.external.kibanaUrl (eq (include "dpe.elastic.bundled" .) "true") }}
{{- if $kbUrl }}
- name: DPE_KIBANA_URL
  value: {{ $kbUrl | quote }}
{{- end }}
{{- if include "dpe.elastic.caSecret" . }}
- name: DPE_ELASTICSEARCH_CA_BUNDLE
  value: /etc/dpe/elastic/ca/{{ include "dpe.elastic.caKey" . }}
{{- end }}
{{- if include "dpe.elastic.apiKeySecret" . }}
- name: DPE_ELASTICSEARCH_API_KEY_FILE
  value: /etc/dpe/elastic/api-key/{{ include "dpe.elastic.apiKeyKey" . }}
{{- end }}
{{- if .Values.platformSecrets.existingSecret }}
- name: DPE_PLATFORM_SECRETS_DIR
  value: /etc/dpe/platform-secrets
- name: DPE_PLATFORM_SECRETS_LAYOUT
  value: flat
{{- end }}
{{- $public := default (ternary (printf "https://%s" .Values.ingress.host) "" .Values.ingress.enabled) .Values.publicUrl }}
{{- if $public }}
- name: DPE_PUBLIC_URL
  value: {{ $public | quote }}
{{- end }}
- name: DPE_OIDC_ISSUER
  value: {{ .Values.oidc.issuer | quote }}
- name: DPE_OIDC_AUDIENCE
  value: {{ .Values.oidc.audience | quote }}
- name: DPE_OIDC_CLIENT_ID
  value: {{ .Values.oidc.clientId | quote }}
{{- with .Values.extraEnv }}
{{ toYaml . }}
{{- end }}
{{- end -}}

{{- define "dpe.imagePullSecrets" -}}
{{- with .Values.images.pullSecrets }}
imagePullSecrets:
{{ toYaml . | indent 2 }}
{{- end }}
{{- end -}}
{{/* Elasticsearch settings. "dpe.elastic.bundled" renders "true" or "" (empty) so it works in `if`. */}}
{{- define "dpe.elastic.bundled" -}}
{{- if eq .Values.elasticsearch.mode "bundled" -}}
{{- if not .Values.elasticsearch.bundled.enabled -}}
{{- fail "elasticsearch.mode is bundled but elasticsearch.bundled.enabled is false" -}}
{{- end -}}
true
{{- else if not (eq .Values.elasticsearch.mode "external") -}}
{{- fail "elasticsearch.mode must be external or bundled" -}}
{{- end -}}
{{- end -}}
{{- define "dpe.elastic.esName" -}}{{ include "dpe.fullname" . }}-elasticsearch{{- end -}}
{{- define "dpe.elastic.kibanaName" -}}{{ include "dpe.fullname" . }}-kibana{{- end -}}
{{- define "dpe.elastic.url" -}}https://{{ include "dpe.elastic.esName" . }}:9200{{- end -}}
{{- define "dpe.elastic.kibanaUrl" -}}https://{{ include "dpe.elastic.kibanaName" . }}:5601{{- end -}}
{{- define "dpe.elastic.certsSecret" -}}{{ include "dpe.fullname" . }}-es-certs{{- end -}}
{{- define "dpe.elastic.credsSecret" -}}{{ include "dpe.fullname" . }}-es-credentials{{- end -}}
{{- define "dpe.elastic.kibanaKeysSecret" -}}{{ include "dpe.fullname" . }}-kibana-keys{{- end -}}
{{- define "dpe.elastic.apiKeySecretName" -}}{{ include "dpe.fullname" . }}-es-api-key{{- end -}}
{{- define "dpe.elastic.caSecret" -}}
{{- if include "dpe.elastic.bundled" . -}}{{ include "dpe.elastic.certsSecret" . }}{{- else -}}{{ .Values.elasticsearch.external.caSecret }}{{- end -}}
{{- end -}}
{{- define "dpe.elastic.caKey" -}}
{{- if include "dpe.elastic.bundled" . -}}ca.crt{{- else -}}{{ .Values.elasticsearch.external.caSecretKey }}{{- end -}}
{{- end -}}
{{- define "dpe.elastic.apiKeySecret" -}}
{{- if include "dpe.elastic.bundled" . -}}{{ include "dpe.elastic.apiKeySecretName" . }}{{- else -}}{{ .Values.elasticsearch.external.apiKeySecret }}{{- end -}}
{{- end -}}
{{- define "dpe.elastic.apiKeyKey" -}}
{{- if include "dpe.elastic.bundled" . -}}api-key{{- else -}}{{ .Values.elasticsearch.external.apiKeySecretKey }}{{- end -}}
{{- end -}}
{{/* Read-only mounts of the CA and API key Secrets (files, never values). Volumes and mounts go together. */}}
{{- define "dpe.elastic.volumeMounts" -}}
{{- if include "dpe.elastic.caSecret" . }}
- {name: es-ca, mountPath: /etc/dpe/elastic/ca, readOnly: true}
{{- end }}
{{- if include "dpe.elastic.apiKeySecret" . }}
- {name: es-api-key, mountPath: /etc/dpe/elastic/api-key, readOnly: true}
{{- end }}
{{- end -}}
{{- define "dpe.elastic.volumes" -}}
{{- if include "dpe.elastic.caSecret" . }}
- name: es-ca
  secret: {secretName: {{ include "dpe.elastic.caSecret" . | quote }}, defaultMode: 0444}
{{- end }}
{{- if include "dpe.elastic.apiKeySecret" . }}
- name: es-api-key
  secret: {secretName: {{ include "dpe.elastic.apiKeySecret" . | quote }}, defaultMode: 0440}
{{- end }}
{{- end -}}
{{/* Image reference pinned by tag and digest: call with .Values.elasticsearch.bundled.image */}}
{{- define "dpe.elastic.image" -}}
{{- printf "%s:%s@%s" .repository .tag (required "elasticsearch.bundled image digest is required (sha256:...)" .digest) -}}
{{- end -}}
{{/* Platform secrets (the per-tenant Kibana signal token) as files. The Secret has keys tenants.<tenant>.<name>. Kubernetes
mounts Secret files owned by root, so an init container running as the service user copies them into a memory-backed
emptyDir as 0400 files it owns; DPE refuses a secret file with group or world permission bits. Rotate the Secret and
restart the pods to pick up the new value. Call the init container with (dict "ctx" . "image" <image values>). */}}
{{- define "dpe.platformSecrets.initContainers" -}}
{{- if .ctx.Values.platformSecrets.existingSecret }}
initContainers:
  - name: platform-secrets
    image: {{ include "dpe.image" (dict "ctx" .ctx "image" .image) | quote }}
    imagePullPolicy: {{ .ctx.Values.images.pullPolicy }}
    command:
      - python
      - -c
      - |
        import os
        src, dst = "/platform-secrets-src", "/etc/dpe/platform-secrets"
        for name in os.listdir(src):
            path = os.path.join(src, name)
            if name.startswith(".") or not os.path.isfile(path):
                continue
            fd = os.open(os.path.join(dst, name), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o400)
            with os.fdopen(fd, "wb") as out, open(path, "rb") as source:
                out.write(source.read())
    securityContext:
      {{- include "dpe.containerSecurityContext" .ctx | nindent 6 }}
    resources:
      requests: {cpu: 10m, memory: 32Mi}
      limits: {memory: 64Mi}
    volumeMounts:
      - {name: platform-secrets-src, mountPath: /platform-secrets-src, readOnly: true}
      - {name: platform-secrets, mountPath: /etc/dpe/platform-secrets}
{{- end }}
{{- end -}}
{{- define "dpe.platformSecrets.volumeMounts" -}}
{{- if .Values.platformSecrets.existingSecret }}
- {name: platform-secrets, mountPath: /etc/dpe/platform-secrets, readOnly: true}
{{- end }}
{{- end -}}
{{- define "dpe.platformSecrets.volumes" -}}
{{- if .Values.platformSecrets.existingSecret }}
- name: platform-secrets-src
  secret: {secretName: {{ .Values.platformSecrets.existingSecret | quote }}, defaultMode: 0444}
- name: platform-secrets
  emptyDir: {medium: Memory, sizeLimit: 1Mi}
{{- end }}
{{- end -}}
{{/* Writable volume for the sign-in secrets (backend local-file) and bootstrap files, API pods only. With more than one API
replica the claim must be ReadWriteMany. */}}
{{- define "dpe.signIn.volumeMounts" -}}
{{- if .Values.signIn.storage.existingClaim }}
- {name: sign-in-data, mountPath: /var/lib/dpe/auth}
{{- end }}
{{- end -}}
{{- define "dpe.signIn.volumes" -}}
{{- if .Values.signIn.storage.existingClaim }}
- name: sign-in-data
  persistentVolumeClaim: {claimName: {{ .Values.signIn.storage.existingClaim | quote }}}
{{- end }}
{{- end -}}
