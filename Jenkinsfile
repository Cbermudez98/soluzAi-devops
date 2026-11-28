// Continuous Delivery for SoporteIA API. Configure this job against main.
// The release artifact is the registry digest recorded in reports/image.txt.

pipeline {
    agent any

    parameters {
        string(name: 'REGISTRY', defaultValue: 'docker.io', trim: true,
               description: 'Registry host, e.g. us-central1-docker.pkg.dev')
        string(name: 'IMAGE_REPO', defaultValue: 'cbermudez98/soporteia-api', trim: true,
               description: 'Image path in the registry, without a tag')
        booleanParam(name: 'USE_AGENT_REGISTRY_AUTH', defaultValue: false,
                     description: 'Use the Docker credential helper configured on the agent')
    }

    options {
        skipDefaultCheckout()
        disableConcurrentBuilds()
        timestamps()
        timeout(time: 30, unit: 'MINUTES')
        buildDiscarder(logRotator(numToKeepStr: '20'))
    }

    stages {
        stage('Checkout') {
            steps {
                checkout scm
                script {
                    env.GIT_COMMIT = sh(script: 'git rev-parse HEAD', returnStdout: true).trim()
                    env.IMAGE_NAME = "${params.REGISTRY}/${params.IMAGE_REPO}"
                    env.IMAGE_TAG = "${env.IMAGE_NAME}:${env.GIT_COMMIT}"
                }
                echo "Commit ${env.GIT_COMMIT} -> image ${env.IMAGE_TAG}"
            }
        }

        stage('Test') {
            steps {
                sh '''
                    python3 -m venv .venv
                    .venv/bin/pip install -q -r requirements-dev.txt
                    .venv/bin/ruff check .
                    .venv/bin/ruff format --check .
                    .venv/bin/pytest --cov=app --cov-fail-under=90 --junitxml=reports/junit.xml
                '''
            }
            post {
                always { junit allowEmptyResults: true, testResults: 'reports/junit.xml' }
            }
        }

        stage('Build Docker image') {
            steps {
                sh '''
                    docker build --label "org.opencontainers.image.revision=$GIT_COMMIT" -t "$IMAGE_TAG" .
                '''
            }
        }

        stage('Scan image (Trivy)') {
            steps {
                sh 'trivy image --severity CRITICAL --ignore-unfixed --exit-code 1 --no-progress "$IMAGE_TAG"'
            }
        }

        stage('Container smoke test') {
            steps {
                sh '''
                    container=$(docker run -d "$IMAGE_TAG")
                    trap 'docker rm -f "$container" >/dev/null' EXIT

                    for attempt in $(seq 1 15); do
                        if docker exec "$container" python -c "from urllib.request import urlopen; print(urlopen('http://127.0.0.1:8080/health', timeout=2).read().decode())"; then
                            exit 0
                        fi
                        sleep 1
                    done
                    docker logs "$container"
                    exit 1
                '''
            }
        }

        stage('Publish image') {
            steps {
                script {
                    if (params.USE_AGENT_REGISTRY_AUTH) {
                        publishImage()
                    } else {
                        withCredentials([usernamePassword(credentialsId: 'registry-credentials',
                                                          usernameVariable: 'REG_USER',
                                                          passwordVariable: 'REG_PASS')]) {
                            publishImage()
                        }
                    }
                }
                archiveArtifacts artifacts: 'reports/image.txt', fingerprint: true
            }
        }
    }

    post {
        cleanup {
            sh 'if [ -n "${IMAGE_TAG:-}" ]; then docker image rm "$IMAGE_TAG" || true; fi'
            deleteDir()
        }
    }
}

def publishImage() {
    sh '''
        set +x
        if [ "$USE_AGENT_REGISTRY_AUTH" = false ]; then
            DOCKER_CONFIG=$(mktemp -d)
            export DOCKER_CONFIG
            trap 'rm -rf -- "$DOCKER_CONFIG"' EXIT
            printf '%s\\n' "$REG_PASS" | docker login "$REGISTRY" --username "$REG_USER" --password-stdin
        fi

        mkdir -p reports
        if ! docker push "$IMAGE_TAG" > reports/push.log 2>&1; then
            cat reports/push.log
            exit 1
        fi
        cat reports/push.log

        digest=$(awk '$2 == "digest:" { print $3 }' reports/push.log)
        printf '%s\\n' "$digest" | grep -Eq '^sha256:[0-9a-f]{64}$'
        printf '%s@%s\\n' "$IMAGE_NAME" "$digest" > reports/image.txt
        cat reports/image.txt
    '''
}
