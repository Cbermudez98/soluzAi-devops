# U3 · Despliegue de SoporteIA en DigitalOcean

El namespace `soporteia` del clúster `do-nyc1-arqsoft-team5` cumple la función de staging prevista en la U2. La API usa un Service interno y una réplica porque mantiene los datos en memoria. Si cambia el pod, se pierde el estado de ese proceso. Helm recupera la configuración y la imagen de la revisión anterior.

## Evidencia del 4 de diciembre de 2026

El job `soporteia-u3-staging` leyó el Jenkinsfile y el chart de la rama `feature/u3-cd-digitalocean`, commit `8263faa`. El [CI de GitHub Actions](https://github.com/Cbermudez98/soluzAi-devops/actions/runs/47445908093) terminó con éxito. Para esta prueba se promovió la imagen Linux amd64 del build de U2, etiquetada con su commit `fa2247ff9c010dbcce2b520a5a213b6635b3b097`. Docker Hub recibió el manifiesto de esa plataforma y le asignó el digest `sha256:c345df1aeb1d3af9b7b70376c54b3da2097cea97addc1315e9aa25933bfe7b16`. Ese es el digest que Jenkins archivó y que usa el Deployment.

| Ejecución | Resultado observado |
|---|---|
| [Build 1 · despliegue](evidencias/u3-cd-build-1.txt) | Jenkins terminó en **SUCCESS**. Helm instaló la revisión 1, la API quedó con una réplica disponible y el Service devolvió `{"status":"ok"}`. |
| [Build 2 · simulacro](evidencias/u3-cd-build-2.txt) | La nueva réplica quedó `0/1` mientras la anterior seguía `1/1` y el Service respondía. Al vencer el plazo de 90 segundos, Helm registró la revisión 2 como fallida y la revisión 3 como `deployed · Rollback to 1`. Jenkins terminó en **FAILURE**, como se esperaba. Después de la reversión se verificaron la sonda original, el digest y la respuesta del Service. |

El simulacro demuestra que Kubernetes mantuvo una réplica disponible durante la prueba observada. El historial permite relacionar el fallo con la revisión que lo corrigió y la comprobación HTTP confirma el resultado desde la interfaz que usan los consumidores.

Capturas de Jenkins: [build exitoso con el digest archivado](evidencias/u3-jenkins-1.png) y [consola del rollback](evidencias/u3-jenkins-2.png).

## Configuración de Jenkins

1. Usar el controlador con el plugin Kubernetes y su nube configurada para lanzar pods en `jenkins`. El agente de compilación necesita Git, Python con venv, Docker y Trivy, como en U2. El agente de despliegue usa Helm 3 y la cuenta de servicio `jenkins/soporteia-cd`.
2. Con los namespaces `jenkins` y `soporteia` creados, aplicar una vez `kubectl --context do-nyc1-arqsoft-team5 apply -f k8s/cd-access.yaml`. El rol permite administrar la release, Deployment, Service y Job de verificación en `soporteia`.
3. En el job Pipeline from SCM, seleccionar la rama que contiene este [Jenkinsfile](../Jenkinsfile). Configurar `REGISTRY` e `IMAGE_REPO` para el registro del equipo. En el flujo completo, Jenkins usa la credencial `registry-credentials` o el helper del agente. Si la imagen es privada, aprovisionar un Secret de lectura de registro en `soporteia` e indicar su nombre en `IMAGE_PULL_SECRET`.

## Despliegue y prueba de recuperación

1. Ejecutar el job después del CI aprobado. Dejar vacío `PUBLISHED_DIGEST` para construir, probar, escanear y publicar. Para promover una imagen previamente validada, usar su repositorio y su digest completo `sha256:…`. En ese modo se reutiliza el artefacto. Registrar el build de origen junto al de promoción.
2. Jenkins archiva `reports/image.txt` y entrega ese mismo valor al [chart](../k8s/chart). Helm espera a que el Deployment esté disponible. Un Job consulta `http://soporteia-api/health` a través del Service y exige el estado JSON `ok`. Solo entonces termina el despliegue.
3. Con una revisión sana desplegada, repetir el build con el mismo digest y `VERIFY_ROLLBACK=true`. La sonda de disponibilidad del nuevo pod consulta una ruta inexistente. Kubernetes conserva el pod sano gracias a `maxUnavailable: 0`. A los 90 segundos Helm revierte la actualización y ejecuta otra vez la verificación HTTP. El build del simulacro debe terminar en **FAILURE**. Desactivar el parámetro en las promociones posteriores.

Conservar el log del build exitoso, el log del simulacro y el historial de Helm. El digest del Deployment debe coincidir con el artefacto de Jenkins. El historial debe mostrar la actualización fallida seguida por una revisión desplegada que recupera la anterior.

```powershell
helm history soporteia-api --kube-context do-nyc1-arqsoft-team5 -n soporteia
kubectl --context do-nyc1-arqsoft-team5 -n soporteia rollout status deployment/soporteia-api
kubectl --context do-nyc1-arqsoft-team5 -n soporteia get deployment soporteia-api -o jsonpath='{.spec.template.spec.containers[0].image}'
kubectl --context do-nyc1-arqsoft-team5 -n soporteia port-forward svc/soporteia-api 18080:80
```

Mientras esté abierto el túnel, ejecutar `Invoke-RestMethod http://localhost:18080/health` en otra terminal. Guardar la respuesta junto con el historial y el digest permite verificar qué revisión atiende peticiones después del rollback.
