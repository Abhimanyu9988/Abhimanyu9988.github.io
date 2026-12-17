# What's working (as of 2026-12-17)

Written by Claude, ChatGPT and Gemini from analytics/ledger.csv. The topic finders read this.

### What's working
- **Small numbers, so treat everything as a hint.** The whole site has 434 views (+44), and the top post has 64. No topic has won yet.
- **dev.to is where the EKS posts get read.** `eks-canary-releases-alb` has 64 dev.to views, 2 reactions and 1 comment, the most engagement of any post. The KEDA post has 40 dev.to views and the ALB ingress post has 30 (+10). The same posts get 1-5 views on the site.
- **Broken-then-fixed and comparison posts do best on the site.** `aws-cli-v2-rust-preview` has 39 views and `argocd-app-wait-fails-on-healthy-rollouts-hpa-degraded` has 25. Both are niche, specific posts, but neither grew in the latest period.
- **The generic `explained/*` pages are weak.** They get 3-4 views each.

### Try next
- **Write more EKS/ECS "break it, then fix it" labs.** Build on the canary and ALB posts. Candidate titles:
  - ALB canary gone wrong: broken target health and a safe rollback.
  - ALB 502/503 during EKS deploys, fixed with preStop hooks and readiness gates, with a checklist of exact `kubectl` and `aws elbv2` commands.
  - EKS pods stuck Pending from IP exhaustion, fixed with VPC CNI prefix delegation.
- **Rework the SQS scale-to-zero post around the symptom.** The backlog grows while workers stay at zero (ECS Fargate or KEDA on EKS). Include the fix, DLQ handling and metrics. Compare it against the canary post after about 2 weeks.
- **Tie the OTel/Splunk posts to AWS container incidents.** One example is the collector restarting mid-outage on EKS, covered with file storage and queue tuning. Include a repo link and before/after dashboards.
- **Publish on the site and dev.to the same day.** Use a canonical link, end with a question, and add tags (#aws, #eks, #kubernetes, #ecs). Link the EKS posts to each other.
- **Post about weekly and check each post at 7 and 14 days.** Pause generic "explained" and AI-news posts. Judge a topic only after about 100 views or repeated engagement.

### Where they disagree
- **Preview and release-candidate posts:** Gemini suggests scheduling labs around AWS betas and Kubernetes release candidates to catch early search traffic. Claude and ChatGPT treat the AWS CLI Rust preview as less aligned with the Container Hero goal and focus on EKS/ECS instead.
- **"Zero code / one flag" titles:** Gemini says these draw more clicks. Claude and ChatGPT don't make this claim. At 10-25 views per post, the evidence is thin.
