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
- name: DPE_SERVICENOW_ALLOWED_HOSTS
  value: {{ .Values.servicenowAllowedHosts | quote }}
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
