{{- /*
This chart is installed only as release "vlab". Under any other name it renders
none of that release's resources, so Helm would delete them: `helm upgrade gbv`
with this chart deletes the Fly platform, which shares the namespace.
*/ -}}
{{- define "vlab.release-guard" -}}
{{- if ne .Release.Name "vlab" -}}
{{- fail (printf "this chart is installed only as release \"vlab\", not %q. Release \"gbv\" is the Fly platform, deployed from the fly repo's devops/vlab chart." .Release.Name) -}}
{{- end -}}
{{- end -}}
