// Jenkinsfile for wescom-matt/ember  (copy to the repo root)
//   main  -> build, test, image, deploy to dev
//   tag   -> build, test, image, deploy to staging, then wait for a person, then prod
// The image lives in the in-cluster registry. Ember on the P1 is not touched by this.

def registry = '10.43.200.50:5000'
// That registry is plain HTTP. Kaniko pushes with --insecure. A pod cannot
// opt into an HTTP pull: each node must already list the registry as insecure.
// If a rollout fails, k8s/deploy.sh prints describe and pod logs.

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
        - {name: PIP_DISABLE_PIP_VERSION_CHECK, value: "1"}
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
  // beforeAgent: a stage that does not apply must not start a pod. Five pods per build filled the ci memory quota.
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
            .venv/bin/mypy ember
            .venv/bin/bandit -q -r ember -c pyproject.toml
            .venv/bin/pytest
          '''
        }
      }
    }
    stage('Image') {
      when { beforeAgent true; anyOf { branch 'main'; buildingTag() } }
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
      when { beforeAgent true; branch 'main' }
      agent { kubernetes { yaml podYaml } }
      steps {
        container('kubectl') {
          sh 'sh k8s/deploy.sh dev 30601'
        }
      }
    }
    stage('Deploy staging') {
      when { beforeAgent true; buildingTag() }
      agent { kubernetes { yaml podYaml } }
      steps {
        container('kubectl') {
          sh 'sh k8s/deploy.sh staging 30602'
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
      when { beforeAgent true; buildingTag() }
      agent { kubernetes { yaml podYaml } }
      steps {
        container('kubectl') {
          sh 'sh k8s/deploy.sh prod 30603'
        }
      }
    }
  }
}
