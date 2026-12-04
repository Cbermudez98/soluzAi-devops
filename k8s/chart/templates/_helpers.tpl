{{- define "soporteia.image" -}}
{{- if not (regexMatch "^[a-z0-9][a-z0-9./:_-]+@sha256:[0-9a-f]{64}$" .Values.image) -}}
{{- fail "image debe ser una referencia de registro con digest sha256" -}}
{{- end -}}
{{- .Values.image | quote -}}
{{- end -}}
