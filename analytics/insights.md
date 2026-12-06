# What's working (as of 2026-12-06)

Written by Claude, ChatGPT and Gemini from analytics/ledger.csv. The topic finders read this.

### What's working
- Numbers are tiny (site 205 views, +64; max 14 per post), so treat all of this as a weak hint.
- Concrete problem → repro → fix posts on OpenTelemetry/Splunk lead the site. Batch-processor deprecation (12, +7), order counting (14, +5) and retry storm (12, +3) have the most momentum.
- Dev.to reaches more people than the site for AWS container posts: canary-on-ALB 64 views, KEDA 40, Java annotation 22, ALB ingress 20. All were flat (+0) this period. The same posts have only 1–2 site views.
- Engagement is almost nil: 3 reactions and 2 comments in total. Use dev.to for distribution, not as proof of demand.
- Monthly recaps (open-source-summary: 0 dev.to views, 3 site views) and off-core posts (Grok, Bitcoin) draw little.

### Try next
- Write AWS-container posts in the working format: a real failure, a lab repro, then a fix. Put the error or symptom in the title. Examples: Fargate tasks stuck in PENDING, IRSA vs Pod Identity misconfig, SQS retry storm with backoff and DLQ.
- Follow up the strongest posts with a queue mini-series: SQS backlog, duplicates and idempotency, DLQs, autoscaling.
- Rework the AWS posts that got dev.to views (canary ALB, KEDA). Give them symptom-led titles and a "what broke" opening. Link them from the OTel posts that get site traffic.
- Post to dev.to with the canonical URL set to the site. Add a hook at the top and a closing question. Share to AWS and container communities and log the channel for each post.
- Strengthen the site versions with a diagram, repo link, commands, cleanup steps and a "what to monitor" checklist.
- Publish about once a week, or every 1–2 weeks. Judge each post at 7 and 30 days, and wait for at least 3 posts before changing direction.
- Pause the monthly summaries or fold them into a newsletter.

### Where they disagree
- **Gemini** says to pivot generic OTel posts toward AWS and to put 100% of writing time on AWS container labs. It also reads "one-line fix" titles as a winning angle. **Claude** says not to over-read the data. The site's best posts are the OTel ones, and the "one-X" titles are not clearly better than other titles.
- **Claude** and **ChatGPT** want to keep the OTel-led format and add AWS depth. **Gemini** wants AWS-first content.
