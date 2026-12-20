# What's working (as of 2026-12-20)

Written by Claude, ChatGPT and Gemini from analytics/ledger.csv. The topic finders read this.

### What's working
- **Treat all of this as a weak hint.** The site has 476 views in total, nearly every post shows +0 on the latest day, and several posts are too new to judge.
- **Dev.to is the best discovery channel for AWS container labs.** Views on dev.to compared with the site:
  - `eks-canary-releases-alb`: 64 vs 5. It also has the only reactions (2) and 1 comment.
  - KEDA/Splunk latency: 40 vs 1.
  - Broken ingress to healthy ALB: 30 on dev.to. The table has no site figure for it.
  - Java-on-EKS annotation: 22 vs 2.
- **On the site itself, the top posts are specific, hands-on fixes.**
  - AWS CLI v2 Rust preview `s3 cp/sync`: 40 views.
  - ArgoCD app-wait failure: 25 views.
  - Gaps of 10–20 views between posts are too small to rank them.
- **Generic explainers and AI-news posts are weak.** The `explained/*` posts get 3–4 views each, and they dilute the AWS containers positioning.

### Try next
- **Publish more EKS/ECS break-and-fix labs.** Show the failure first, then the evidence, root cause, fix and cleanup. Example topics:
  - ALB 502s after a deployment
  - OOMKilled pods
  - Pods stuck Pending
  - Fargate health-check restarts
  - IAM roles for service accounts (IRSA)
  - Gateway API migration
- **Build an autoscaling series.** Cover KEDA on SQS depth, scale-on-latency and Fargate scale-to-zero. Group the series on the site with links between posts.
- **Keep cross-posting to dev.to, with a canonical link to the site.** Add a clear call-to-action to the lab repo.
- **Use searchable titles:** exact error messages and "X vs Y".
- **Change one thing at a time.** For example, retitle the SQS Fargate post (10 dev.to views, 2 site views) and add a diagram.
- **Add proof to every post:** GitHub repo, diagram, services used, cost and a "what this proves" section.
- **Record which channel each view comes from.**
- **Cut or pause** the explainers, AI-model comparisons and the monthly summary.
- **Publish one lab a week** on a consistent mid-week day. After about 4 weeks, compare by topic cluster rather than by single post.

### Where they disagree
- **Role of dev.to:**
  - Claude wants to fix site distribution with a series page, internal links and one AWS-focused community share per post.
  - ChatGPT treats dev.to as top-of-funnel and the site as the Hero portfolio, then shares to LinkedIn.
  - Gemini says to keep syndicating and push readers to the site.
- **When to judge results:** ChatGPT says wait 7–14 days. Claude says wait 2–4 weeks or about 100 views.
- **Explainers:** Gemini says drop them completely. Claude says cut or pause them.
- **ECS Fargate:** Gemini says it is too early to write off despite low views.
