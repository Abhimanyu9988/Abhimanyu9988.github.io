# What's working (as of 2026-12-19)

Written by Claude, ChatGPT and Gemini from analytics/ledger.csv. The topic finders read this.

### What's working
- **Caveat:** Volumes are tiny. The site has 465 views (+31), and the top post has 40. Treat everything below as a directional hint, not a result.
- **Dev.to reaches readers; the site mostly doesn't yet.** `eks-canary-releases-alb` has 64 Dev.to views, 2 reactions and 1 comment, against 5 site views. The KEDA post has 40 against 1. `from-broken-ingress-to-healthy-alb` has 30 on Dev.to. Dev.to views were flat (+0) this period.
- **Specific problem, comparison or version posts lead on the site.** `aws-cli-v2-rust-preview…native-vs-python` has 40 views. `argocd-app-wait-fails…` has 25. Several Kubernetes and observability posts have 14–16.
- **Hands-on "break it, then fix it" EKS and ALB labs** have the best early engagement and fit the Container Hero goal.
- **Broad explainers are weak.** Most `explained/*` pages have 3–4 views. The monthly summary and the micro release-note posts are also low.

### Try next
- **Write 2–3 more reproducible EKS or ECS failure labs.** Use a before and after, a numbers table, copy-paste commands and a GitHub repo. Example titles:
  - ALB canary stuck at 0%.
  - 502s after an ingress change.
  - Pods stuck terminating during ALB deregistration.
  - ECS circuit breaker versus health-check grace period.
- **Build an AWS containers series** with an index page that links the existing KEDA, ALB, canary and ECS posts.
  - Revisit ECS scale-to-zero with real cost numbers. One low-view post is too little to drop ECS.
  - Keep observability content only when it is tied to EKS or ECS.
- **Fix distribution.**
  - Publish on the site and cross-post to Dev.to the same day, with the canonical URL pointing to your site.
  - Share each post where AWS and Kubernetes readers already are, such as r/aws, r/kubernetes, LinkedIn and Community Builders.
  - Distribution is likely the bottleneck, not topic.
- **Stop or merge the `explained/what-is-*` stubs.**
- **Measure.**
  - Record views at 7 and 30 days, plus reactions, comments and referrers.
  - Wait for 3–5 examples of a post type before drawing conclusions.
  - Also build non-traffic Hero evidence: talks, repos, re:Post answers and Community Builder status.

### Where they disagree
- **Topic breadth:** Gemini says to focus exclusively on AWS container labs. ChatGPT and Claude also want a narrower mix, but they would keep ECS and observability posts when tied to containers. Claude would also trim off-topic Splunk, OTel and Grok posts.
- **Version and preview posts:** Gemini wants more of them, such as Kubernetes RC and new CLI features. ChatGPT calls very niche release-note posts weak.
- **Cadence:** ChatGPT suggests one post a week, published Tuesday to Thursday morning. The others give no schedule.
