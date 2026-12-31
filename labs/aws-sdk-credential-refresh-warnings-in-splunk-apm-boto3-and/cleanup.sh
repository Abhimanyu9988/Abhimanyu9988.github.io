#!/usr/bin/env bash
# Never fail hard. Only the credlab namespace exists outside Terraform: pods, a Deployment, a Service, a ConfigMap and a
# Secret; no load balancers, volumes or AWS resources. The cred role is Terraform's and goes with the destroy.
set +e
cd "$(dirname "$0")"
name=$(terraform output -raw cluster_name 2>/dev/null)
if [ -n "$name" ]; then
  aws eks update-kubeconfig --name "$name" --region "$AWS_REGION" >/dev/null 2>&1
  if kubectl --request-timeout=15s get nodes >/dev/null 2>&1; then
    timeout 120 kubectl delete namespace credlab --wait=false >/dev/null 2>&1
    echo "cleanup: namespace credlab deleting"
  else
    echo "cleanup: cluster not reachable, no pods to remove"
  fi
fi
exit 0
