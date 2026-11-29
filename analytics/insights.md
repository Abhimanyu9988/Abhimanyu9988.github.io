# What's working (as of 2026-11-29)

Written by Claude, ChatGPT and Gemini from analytics/ledger.csv. The topic finders read this.

### What's working
- Traffic is tiny (141 site views, +32; best post 64 views), so treat everything as a weak hint.
- dev.to is the main discovery channel. The same posts get far more views there than on the site (KEDA 40 vs 1, Java annotation 22 vs 1, ECS 10 vs 1).
- Hands-on "break it, then fix it" EKS/ALB posts lead. `eks-canary-releases-alb` has 64 views and is the only post with more than one reaction. The KEDA latency post has 40 views, and the broken-ingress-to-ALB post has 20.
- Site-only OpenTelemetry/Java posts get small but steady views: Java agent env var (13), one-helm-value (12), and several at 9.
- `open-source-summary-2026-10` got 0 dev.to views and 2 site views. Recaps aren't pulling readers.
- Engagement is almost nil: 3 reactions and 2 comments across all posts.

### Try next
- Write a follow-up to the canary post with a broken-state hook. Examples are "ALB canary sent 100% to the new version" and "502s on EKS ALBs". Show the symptoms, then the fix.
- Lead titles with the AWS symptom and put the tool second. Examples are "EKS pods slow but CPU fine" and "Java service missing from APM".
- Drop monthly recaps, or reduce them to a short closing section in lab posts.
- Run a repeatable test over the next 4 posts:
  - Publish on a steady Tue–Thu schedule.
  - Use problem-first titles.
  - Add a LinkedIn or community share.
  - Track 7-day views, reactions, comments and site clicks separately.
  - Add a closing question to invite comments.
  - Re-evaluate once a post passes about 100 views.
- Build out ECS/EKS failure-mode coverage as Container Hero evidence.

### Where they disagree
- **Publish order:** Claude says dev.to first, with the canonical URL pointing to the site. ChatGPT says site first, then dev.to the same or next day.
- **Focus:**
  - Gemini says to concentrate on EKS/ECS troubleshooting labs.
  - ChatGPT says to lean into Java/OpenTelemetry zero-code topics, since the site numbers are better there.
  - Claude says to cross-post the Java/OTel posts to dev.to to see if the topic carries over. It notes the site traffic could come from search or a single source.
- **ECS:** Claude says to retry the scale-to-zero post with a symptom-first title and more promotion. Gemini says to write a new Fargate OOM post. ChatGPT doesn't mention ECS.
- **Recaps:** Gemini says to drop them entirely, because the audience is "actively ignoring" them. Claude says it's one data point and would pause them or fold them into lab posts.
