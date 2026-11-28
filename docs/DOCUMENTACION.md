# SoporteIA API · Actividad 3

**Fundamentos de DevOps · Laboratorio técnico de CI/CD**

La Actividad 3 implementa la primera fase de la arquitectura de SoporteIA. GitHub Actions valida el código con cada push o pull request. Jenkins define la entrega de una imagen Docker escaneada y trazable a un commit. La imagen publicada es la entrada para el despliegue posterior con Helm en Kubernetes.

## 1. Contexto y alcance

SoporteIA es una plataforma de atención para tiendas en línea. El caso de la Unidad 2 describe entregas manuales cada dos semanas, de unas tres horas por salida, con pruebas manuales y reversión manual. El laboratorio convierte la validación y el empaquetado en pasos repetibles y visibles para desarrollo e infraestructura.

La [API FastAPI](../app/) representa el servicio de agentes de Python del diseño. Resuelve consultas de tiendas, pedidos y chat con datos en memoria y un agente determinista. Esto permite ejecutar la suite sin acceso a tiendas reales, ADK o Gemini. Las pruebas miden el comportamiento de este prototipo.

```mermaid
flowchart LR
    Dev[Push o PR en GitHub] --> CI[GitHub Actions]
    CI --> Checks[Lint, compilación, pytest y seguridad]
    Checks --> Image[Build de CI, /health y Trivy]
    Image -->|CI exitoso en main| Jenkins[Jenkins iniciado desde main]
    Jenkins --> Delivery[Checkout, pruebas, build, Trivy y /health]
    Delivery --> Registry[Registro Docker con etiqueta del commit y digest]
    Registry -.->|Fase posterior| Staging[Helm en GKE staging]
    Staging -.->|Evaluación y carga| Prod[Argo Rollouts en producción]
```

## 2. Integración continua con GitHub Actions

El [workflow de CI](../.github/workflows/ci.yml) ejecuta automáticamente todos los push y pull requests. También admite ejecución manual. Un evento nuevo del mismo tipo sobre la misma referencia cancela la ejecución anterior. El token del workflow tiene permisos de lectura de contenido.

| Job | Pasos y criterio de aceptación |
|---|---|
| **Static analysis** | Checkout, instalación en un entorno Python 3.13 y validación con `ruff check` y `ruff format --check`. |
| **Tests and coverage** | Checkout, instalación aislada, compilación con `compileall` y pruebas con pytest. La cobertura debe alcanzar el 90 %. El job adjunta `coverage.xml` y `junit.xml`. |
| **Security** | Checkout con historial completo, análisis de secretos con Gitleaks y auditoría de dependencias de ejecución con `pip-audit`. |
| **SonarQube Cloud analysis** | Espera a las pruebas y descarga `coverage.xml` y `junit.xml`. Analiza `app/` y `tests/` en [SonarQube Cloud](https://sonarcloud.io) con la configuración de [`sonar-project.properties`](../sonar-project.properties) y espera el resultado del Quality Gate. Si el Quality Gate falla, el job falla. Se ejecuta en `main` y en pull requests, que son los análisis que permite el plan gratuito; en un push a otra rama se omite. Sin el secret `SONAR_TOKEN` (por ejemplo, en PR desde forks) el análisis se omite con una advertencia. |
| **Image build** | Espera a los cuatro jobs anteriores. Construye la imagen local, prueba el arranque mediante `/health` y ejecuta Trivy. Una vulnerabilidad crítica con corrección disponible hace fallar el job. |

### Configuración de SonarQube Cloud (una sola vez)

El secret de GitHub solo lo puede crear un administrador del repositorio:

1. En [sonarcloud.io](https://sonarcloud.io), la organización del equipo es `soluzai-devops` y el proyecto `soluzAi-devops` (clave `soluzai-devops_soluzai-devops`), creado manualmente. Estos valores están en [`sonar-project.properties`](../sonar-project.properties).
2. En **Branches**, renombrar la rama principal de `master` a `main` para que coincida con la del repositorio.
3. En **My Account → Security**, generar un token y guardarlo como secret `SONAR_TOKEN` del repositorio (`gh secret set SONAR_TOKEN`).

Los checks quedan visibles en el PR. Para hacer obligatorio el control antes de integrar a `main`, se pueden configurar los cinco jobs como comprobaciones requeridas en GitHub. [Reglas de protección de rama](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)

## 3. Entrega continua con Jenkins

El [Jenkinsfile](../Jenkinsfile) contiene un pipeline declarativo con Docker y Trivy. El registro se configura en el job. Se valida el contenedor que se va a publicar y se archiva su referencia por digest para poder promover esa misma imagen a futuros entornos.

| Stage | Qué hace | Justificación |
|---|---|---|
| **Checkout** | Obtiene el código desde SCM y lee el SHA completo de Git. | Relaciona el build y la etiqueta con el código fuente. |
| **Test** | Instala las dependencias, ejecuta Ruff y pytest con cobertura mínima del 90 % y publica JUnit. | Repite los controles funcionales sobre el código que Jenkins va a empaquetar. |
| **Build Docker image** | Construye desde el Dockerfile con etiqueta y metadato OCI del commit. | Permite rastrear el ejecutable y evita depender de una etiqueta móvil. |
| **Scan image (Trivy)** | Bloquea ante vulnerabilidades críticas con corrección disponible. | Revisa la imagen que Jenkins publicaría, incluidos los componentes del sistema. |
| **Container smoke test** | Arranca la imagen y consulta `/health` desde el contenedor. | Confirma que el proceso real inicia antes de compartir la imagen. |
| **Publish image** | Autentica el cliente Docker, publica la etiqueta SHA y archiva `reports/image.txt` con la referencia `imagen@sha256:…`. | Da a operaciones una referencia verificable que identifica el mismo artefacto en cada entorno. |

### Configuración del job

1. En Jenkins, crear un **Pipeline** con **Pipeline script from SCM**, seleccionar Git, apuntar al [repositorio público](https://github.com/Cbermudez98/soluzAi-devops), configurar la rama `*/main` y dejar `Jenkinsfile` como ruta. Usar un agente Linux con Git, Python 3.13 con `venv`, Docker y Trivy, y los plugins Pipeline, Git, Credentials Binding, JUnit y Timestamper. [Configuración de Pipeline desde SCM](https://www.jenkins.io/doc/book/pipeline/getting-started/)
2. Configurar `REGISTRY` e `IMAGE_REPO` con un destino donde el agente tenga permiso de escritura. Para Docker Hub, usar `docker.io` y `cuenta/soporteia-api` con una credencial de usuario y token llamada `registry-credentials`. Para Artifact Registry, usar `REGION-docker.pkg.dev` y `PROYECTO/REPOSITORIO/soporteia-api`. Si el agente ya dispone de un helper Docker autenticado, activar `USE_AGENT_REGISTRY_AUTH`.
3. Para el laboratorio, iniciar el job después de un CI exitoso en `main` y comprobar que el SHA que imprime **Checkout** coincide con el de esa ejecución. Este paso de coordinación es manual. La consola muestra el push y el digest, y Jenkins conserva `reports/image.txt` como artefacto del build.

## 4. Decisiones respecto a la arquitectura de la Unidad 2

| Área | Aplicación en el laboratorio y evolución |
|---|---|
| **Flujo de trabajo** | GitHub aloja código, configuración y resultados de CI. Las etapas versionadas permiten que ambas células revisen y reproduzcan el flujo que antes operaba una sola persona. Jenkins conserva la responsabilidad de la entrega. |
| **Calidad y seguridad** | Ruff revisa sintaxis, estilo e importaciones en cambios pequeños. Gitleaks y Trivy trasladan las comprobaciones de secretos e imagen al pipeline. `pip-audit` verifica dependencias durante CI. SonarQube Cloud aporta el análisis amplio previsto en el diseño (bugs, code smells, vulnerabilidades, duplicación y cobertura) con un Quality Gate que bloquea el CI. Dependabot propondrá cambios de dependencias por PR. |
| **Empaquetado y registro** | Docker empaqueta código y entorno de ejecución en la misma imagen. Artifact Registry es el destino de la arquitectura. El mismo Jenkinsfile admite Docker Hub para el laboratorio. El digest facilita promover o volver a seleccionar un artefacto ya publicado. |
| **Agente y staging** | Pytest comprueba la API y el agente simulado. La arquitectura siguiente incorpora ADK y Gemini, evaluación con promptfoo y pruebas con k6 en staging; la meta de latencia p95 de menos de 3 segundos corresponde a esa fase. |
| **Despliegue y operación** | GKE, Helm, Argo Rollouts, Terraform, gestión de secretos, monitoreo y telemetría forman parte de la arquitectura objetivo. Los [manifiestos base](../k8s/) sirven de referencia para la fase de Kubernetes. |
| **Demostración en Cloud Run** | El [workflow de demostración](../.github/workflows/deploy.yml) se inicia manualmente desde `main` con la configuración de GCP del [README](../README.md#configuración-de-gcp-una-sola-vez). Es un entorno adicional. El artefacto de entrega de la Actividad 3 lo define Jenkins. |

Los controles de CI reducen el tiempo hasta detectar una regresión. La referencia por digest permite que el equipo comparta el resultado de la entrega. La frecuencia de despliegue, el lead time, el tiempo de recuperación y la tasa de fallos son objetivos del proyecto que se medirán cuando exista un entorno de despliegue.

## 5. Evidencias y trazabilidad de la rúbrica

| Criterio de la Actividad 3 | Evidencia |
|---|---|
| **Automatización de CI** | [Configuración de CI](../.github/workflows/ci.yml) y [ejecución automática por push en `main`](https://github.com/Cbermudez98/soluzAi-devops/actions/runs/46102333743), con cuatro jobs exitosos en el commit `4c50c9b`. La captura corresponde a la versión publicada en ese commit. |
| **Stages de CD** | [Jenkinsfile](../Jenkinsfile), sección 3 y captura del build local #1 de Jenkins. Las seis etapas terminaron correctamente. |
| **Herramientas** | Las secciones 2 a 4 explican la función de cada herramienta y su relación con SoporteIA. |
| **Documentación técnica** | Diagrama del flujo, descripción de etapas, configuración del job y capturas de GitHub Actions y Jenkins en este documento. |
| **Repositorio** | [GitHub público](https://github.com/Cbermudez98/soluzAi-devops) con [código](../app/), [pruebas](../tests/), [Dockerfile](../Dockerfile), [configuración CI](../.github/workflows/ci.yml), [configuración CD](../Jenkinsfile) y [guía de ejecución](../README.md#desarrollo-local-virtualenv). |

![GitHub Actions, ejecución CI 5 con los cuatro jobs exitosos](evidencias/01-ci-ejecucion.png)

La verificación local con Python 3.13 produjo **31 pruebas aprobadas y 99,76 % de cobertura**. Pasaron también el lint y la comprobación de formato. El [job histórico de pruebas y cobertura](https://github.com/Cbermudez98/soluzAi-devops/actions/runs/46102333743/job/140847347852) corresponde al CI mostrado en la captura.

![Jenkins local, build 1 con las seis etapas exitosas y el artefacto image.txt](evidencias/02-jenkins-etapas.png)

El build #1 de Jenkins se ejecutó sobre una copia local del código de la entrega, con el SHA de prueba `fa2247ff9c010dbcce2b520a5a213b6635b3b097`. Ejecutó 31 pruebas, escaneó la imagen con Trivy, verificó `/health` y publicó en un registro Docker temporal. Se recuperó la imagen desde ese registro usando la referencia que Jenkins archivó en `reports/image.txt`.

```text
127.0.0.1:15000/soporteia-api@sha256:120057165b137c0513f0e89da95816a84135ee164ef3e423b75231d52495b3c0
```

## Referencias

- *Guía de actividades. Flujos de entrega eficientes: CI/CD y automatización*, Actividad 3, pp. 7–10.
- Jiménez Camargo, C. M., Bermúdez Sierra, C. I. y Pinto Román, J. S. (2026). *Arquitectura DevOps para SoporteIA*. Unidad 2, Actividad 2, pp. 2–9.
- Kim, G., Humble, J., Debois, P., Willis, J. y Forsgren, N. (2022). *Manual de DevOps: Transformación exitosa de equipos, herramientas e infraestructura* (2.ª ed.). dpunkt.
- Turnbull, J. (2014). *The Docker Book: Containerization is the new virtualization*. Turnbull Press.
