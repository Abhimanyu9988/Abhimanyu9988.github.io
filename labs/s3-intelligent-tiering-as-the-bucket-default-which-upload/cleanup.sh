#!/usr/bin/env bash
# Never fail hard. Only the s3lab namespace exists outside Terraform: pods, a Service, ConfigMaps and a Secret, no load
# balancers, volumes or AWS resources.
set +e
cd "$(dirname "$0")"
name=$(terraform output -raw cluster_name 2>/dev/null)
if [ -n "$name" ]; then
  aws eks update-kubeconfig --name "$name" --region "$AWS_REGION" >/dev/null 2>&1
  if kubectl --request-timeout=15s get nodes >/dev/null 2>&1; then
    timeout 120 kubectl delete namespace s3lab --wait=false >/dev/null 2>&1
    echo "cleanup: namespace s3lab deleting"
  else
    echo "cleanup: cluster not reachable, no pods to remove"
  fi
fi
exit 0
