# What's working (as of 2026-12-13)

Written by Claude, ChatGPT and Gemini from analytics/ledger.csv. The topic finders read this.

### What's working
- The site is at 348 views (+143), but no post has more than 64 views, so treat everything as directional. Most of the +143 isn't tied to any one post.
- On the site, specific "tool X breaks or behaves differently, here's the lab" posts lead. These are the AWS CLI v2 Rust preview (38 views) and Argo CD app-wait/HPA Degraded (24 views). The gap between them is too small to call a winner.
- Dev.to is where the EKS and container posts get seen. `eks-canary-releases-alb` has 64 views, 2 reactions and 1 comment. The KEDA-on-EKS post has 40 views. The same posts have only 1–5 views on the site.
- Engagement is near zero everywhere. There are 2 reactions and 2 comments across all posts, and Dev.to isn't visibly sending traffic back to the site.
- Generic Splunk/OTel release-note and AI-token posts are small (1–14 views). That is too few views to show the topics fail.

### Try next
- Write 2–4 failure-first AWS container labs, with the symptom and the AWS service in the title.
  - Argo CD/Rollouts + HPA follow-up.
  - ALB 502/503 during deploys, or Security Group/TargetGroupBinding debugging.
  - ECS Fargate scale-to-zero with measured cold starts.
- Include an architecture diagram, exact commands, events, the fix, cleanup, a repo link, a cost note and before/after numbers.
- Test title rewrites ("symptom + service") on two existing AWS posts. Compare views over 2–3 weeks.
- Add a specific CTA and a closing question to get comments. Put canonical and repo links in each Dev.to cross-post. Share a short summary on LinkedIn/X or Reddit to see which channel sends traffic.
- Aim for about one lab a week. Re-check after about 8 posts or 4 weeks before dropping any topics.

### Where they disagree
- **Splunk/OTel content:** Gemini says it dilutes the Container Hero push. ChatGPT would keep a thread of it, made AWS-container-specific and failure-driven (e.g. the OTel collector restarting mid-outage on EKS). Claude would keep it as a minority.
- **Publishing order:** Claude says Dev.to first, then the site with a canonical link. ChatGPT and Gemini say the site first for SEO, then Dev.to with a canonical link (ChatGPT suggests 12–24 hours later).
