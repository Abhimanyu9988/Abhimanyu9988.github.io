# What's working (as of 2026-12-27)

Written by Claude, ChatGPT and Gemini from analytics/ledger.csv. The topic finders read this.

### What's working
- **Data is thin.** The site has 523 views (+47), and most posts have under 20. Treat the patterns below as directional.
- **Break-it-then-fix-it posts lead on the site.** The two top posts are the AWS CLI v2 Rust preview comparison (40 views) and the ArgoCD wait failure on healthy rollouts with HPA (26). Each names a specific symptom or version change.
- **dev.to is the discovery channel for EKS and container posts.**
  - ALB canary: 64 views on dev.to vs 5 on the site.
  - KEDA latency scaling: 40 vs 1.
  - Java annotation on EKS: 22 vs 2.
  - Broken ingress to ALB: 30 on dev.to.
- **Engagement is almost nil.** dev.to has 2 reactions and 2 comments in total. The comments are on the canary and Java-annotation posts.
- **Generic `explained/*` posts and AI explainers sit at the bottom** with 2–5 views each. They don't fit the AWS Container Hero goal. AI content only gets views when it is practical DevOps work, such as the Claude DevOps task comparison (16).

### Try next
- Write 2–3 more AWS container failure labs. Use the exact symptom in the title, a reproducible setup, and the fix. Ideas:
  - EKS pods Pending from VPC CNI IP exhaustion.
  - Fargate CannotPullContainerError.
  - ALB 502/504 during rolling deploys.
  - Argo Rollouts + ALB + HPA showing Degraded.
  - KEDA vs ECS autoscaling for queue workers.
- Frame observability posts (OTel on EKS, SQS tracing, collector restarts) as AWS container troubleshooting.
- Add a GitHub repo with Terraform or eksctl for each lab. Link related posts into a series, for example "EKS traffic: ingress → canary → autoscaling".
- End each post with a specific question to prompt comments.
- Share in one or two communities per post, such as r/aws, r/kubernetes or Community Builders. Track which ones send views.
- Judge results after about 4 weeks and 3 posts. Treat anything under about 30 views as unproven.

### Where they disagree
- **Cross-post timing.** Claude says post on dev.to first or at the same time, with a canonical link to the site. ChatGPT says publish on the site first, then dev.to the same or next day. Gemini says cross-post immediately.
- **What to do with the explainers.** Claude says cut or pause them. Gemini says drop the "101" posts and keep AI only when it is tied to container work. ChatGPT only notes that they are off-goal.
- **Extra channels.** Only ChatGPT suggests LinkedIn/X threads.
