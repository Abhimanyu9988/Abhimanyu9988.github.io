# What's working (as of 2026-12-15)

Written by Claude, ChatGPT and Gemini from analytics/ledger.csv. The topic finders read this.

### What's working
- **Treat everything as directional.** The site has 390 views (+42) and the top post has 64. Most posts moved by +0 to +2, so small gaps between posts are noise.
- **Dev.to is the main discovery channel.** `eks-canary-releases-alb` has 64 Dev.to views, 2 reactions and 1 comment, against 5 site views. The KEDA post has 40 Dev.to views against 1 on the site. The Java-on-EKS annotation post has 22 views and 1 comment.
- **Concrete, searchable posts lead on the site.** The AWS CLI v2 Rust preview S3 post has 39 views and the Argo CD/HPA degraded post has 25. Both name a tool and a symptom or comparison. Many Splunk/OTel config posts sit at 1 to 14 views.
- **EKS ops labs (ALB, autoscaling, rollouts) are the strongest early theme.** Topic and distribution can't be separated yet.

### Try next
- **Publish repro-then-fix EKS/ECS labs, one per week for 6 to 8 weeks.**
  - Ideas: Pods stuck Pending (Karpenter or VPC CNI IP exhaustion), 502/504 during rolling deploys, and canary rollback with the AWS Load Balancer Controller.
  - Use symptom-plus-tool titles.
- **Cross-post every new post to Dev.to the same day.** Set the canonical link to the site. Also cross-post the Argo CD/HPA and AWS CLI posts, which are site-only. Post Tue to Thu mornings and compare views by channel.
- **Make each post a lab artifact:** diagram, Terraform/manifests, exact commands, evidence, cleanup, and a GitHub repo. For the Hero nomination, engagement and community impact matter more than raw views. Add AWS re:Post answers and talks.
- **Judge a topic only after 3 to 4 posts and about 4 weeks live.** Track views, reactions and comments per channel. End posts with a direct question to draw comments.
- **Lean toward AWS-native tooling** (X-Ray, Container Insights) over Splunk-specific config posts.

### Where they disagree
- **Tool-preview and comparison posts:** Gemini reads the AWS CLI result as a sign readers like head-to-head comparisons of new AWS tooling. Claude would cut one-off tool-preview and AI-cost posts unless they tie to AWS containers.
- **ECS:** Gemini says it's too early to drop ECS after the low scale-to-zero numbers (12 total views). It suggests a comparison-style ECS post. ChatGPT counts ECS among the Dev.to underperformers. Claude says the AWS container posts sit in the low tens of views and doesn't single ECS out.
- **KEDA:** ChatGPT and Gemini count it as a win. Claude notes it has no reactions and only 1 site view.
