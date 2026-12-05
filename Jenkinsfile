// Jenkinsfile for wescom-matt/ember  (copy to the repo root)
//   main  -> build, test, image, deploy to dev
//   tag   -> build, test, image, deploy to staging, then wait for a person, then prod
// The image lives in the in-cluster registry. Ember on the P1 is not touched by this.

def registry = '10.43.200.50:5000'

def podYaml = '''
apiVersion: v1
kind: Pod
spec:
  serviceAccountName: jenkins-agent
  securityContext:
    runAsUser: 1000
    runAsGroup: 1000
    fsGroup: 1000
  containers:
    - name: jnlp
      image: jenkins/inbound-agent:3396.ve02b_5cde31b_2-5-jdk21
      resources:
        requests: {cpu: 100m, memory: 256Mi}
        limits: {memory: 512Mi}
      volumeMounts:
        - {name: mirror, mountPath: /git-mirror, readOnly: true}
    - name: python
      # Full image, already cached on the Mint. Slim has no git or curl.
      # The v0.6 mirror tests need git. systemctl is absent, so that test skips.
      image: python:3.12
      command: [cat]
      tty: true
      env:
        - {name: HOME, value: /tmp}
        - {name: PIP_CACHE_DIR, value: /cache/pip}
      resources:
        requests: {cpu: 500m, memory: 512Mi}
        limits: {cpu: "2", memory: 2Gi}
      volumeMounts:
        - {name: cache, mountPath: /cache}
    - name: kaniko
      image: gcr.io/kaniko-project/executor:v1.24.0-debug
      command: [/busybox/cat]
      tty: true
      securityContext:
        runAsUser: 0
      resources:
        requests: {cpu: 500m, memory: 512Mi}
        limits: {cpu: "2", memory: 2Gi}
    - name: kubectl
      image: alpine/k8s:1.37.3
      command: [cat]
      tty: true
      resources:
        requests: {cpu: 50m, memory: 64Mi}
        limits: {memory: 256Mi}
  volumes:
    - name: cache
      persistentVolumeClaim:
        claimName: ci-cache
    - name: mirror
      hostPath:
        path: /home/mwescom/git-mirror
        type: Directory
'''

pipeline {
  agent none
  options {
    timeout(time: 60, unit: 'MINUTES')
    disableConcurrentBuilds()
    buildDiscarder(logRotator(numToKeepStr: '15'))
    timestamps()
  }
  environment {
    IMAGE_REPO = "${registry}/ember"
  }
  stages {
    stage('Build and test') {
      agent { kubernetes { yaml podYaml } }
      steps {
        container('python') {
          sh '''
            set -eu
            python -m venv .venv
            .venv/bin/pip install --require-hashes -r requirements.txt
            .venv/bin/pip install --require-hashes -r requirements-dev.txt
            .venv/bin/ruff check .
            .venv/bin/bandit -q -r ember -c pyproject.toml
            .venv/bin/pytest
          '''
        }
      }
    }
    stage('Image') {
      when { anyOf { branch 'main'; buildingTag() } }
      agent { kubernetes { yaml podYaml } }
      steps {
        script {
          env.IMAGE_TAG = env.TAG_NAME ?: "dev-${env.GIT_COMMIT.take(8)}"
        }
        container('kaniko') {
          sh '''
            /kaniko/executor \
              --context "$WORKSPACE" \
              --dockerfile "$WORKSPACE/Dockerfile" \
              --destination "$IMAGE_REPO:$IMAGE_TAG" \
              --insecure --skip-tls-verify
          '''
        }
      }
    }
    stage('Deploy dev') {
      when { branch 'main' }
      agent { kubernetes { yaml podYaml } }
      steps {
        container('kubectl') {
          sh '''
            set -eu
            sed -e "s|__IMAGE__|$IMAGE_REPO:$IMAGE_TAG|" -e "s|__NODEPORT__|30601|" k8s/ember.yaml \
              | kubectl -n dev apply -f -
            kubectl -n dev rollout status deployment/ember --timeout=180s
          '''
        }
      }
    }
    stage('Deploy staging') {
      when { buildingTag() }
      agent { kubernetes { yaml podYaml } }
      steps {
        container('kubectl') {
          sh '''
            set -eu
            sed -e "s|__IMAGE__|$IMAGE_REPO:$IMAGE_TAG|" -e "s|__NODEPORT__|30602|" k8s/ember.yaml \
              | kubectl -n staging apply -f -
            kubectl -n staging rollout status deployment/ember --timeout=180s
          '''
        }
      }
    }
    stage('Approve prod') {
      when { buildingTag() }
      agent none
      steps {
        timeout(time: 1, unit: 'DAYS') {
          input message: "Deploy ${env.TAG_NAME} to prod?", ok: 'Deploy', submitter: 'admin'
        }
      }
    }
    stage('Deploy prod') {
      when { buildingTag() }
      agent { kubernetes { yaml podYaml } }
      steps {
        container('kubectl') {
          sh '''
            set -eu
            sed -e "s|__IMAGE__|$IMAGE_REPO:$IMAGE_TAG|" -e "s|__NODEPORT__|30603|" k8s/ember.yaml \
              | kubectl -n prod apply -f -
            kubectl -n prod rollout status deployment/ember --timeout=180s
          '''
        }
      }
    }
  }
}
