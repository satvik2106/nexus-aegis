# Kubernetes

A single-cluster demonstration deployment. It mirrors docker-compose, with one difference: the remediation
sandbox needs a Docker socket and is **not** deployed, so candidate code is never executed here.

```sh
# 1. Build the images and load them into the cluster (minikube shown).
docker compose build api web sim-api-gateway
for i in nexus-aegis-backend nexus-aegis-web nexus-aegis-sim; do minikube image load $i:latest; done

# 2. Create the secrets from your .env (never commit them).
kubectl create namespace nexus-aegis
kubectl -n nexus-aegis create secret generic nexus-secrets --from-env-file=.env

# 3. Apply. An ingress-nginx controller must be installed (minikube addons enable ingress).
kubectl apply -k infrastructure
```

Then open `http://nexus.localtest.me` (with minikube on Docker, run `minikube tunnel`).
Network policies are only enforced if the cluster's network plugin supports them.
