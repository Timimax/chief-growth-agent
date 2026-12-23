# One recorded run

Recorded 23 December 2026 with `gemini-3.5-flash-lite` by `record_run.py`. The client and lead are fictional and the tools are offline, so nothing was sent. The agents' decisions are the model's own and unedited.

**Task:** Sam Example (sam@example.com) commented on our Instagram post and wants to talk to someone about the course. Save Sam as a lead, book a consultation for Tuesday at 10:00, and email Sam a confirmation. Then tell me what was done.

## What each agent did

1. **chief_growth_agent** calls `transfer_to_agent(agent_name='lead_tracking_agent')`
2. **lead_tracking_agent** calls `add_lead(name='Sam Example', source='Instagram', interest='the course', email='sam@example.com')`
3. **lead_tracking_agent** gets back `Added sam@example.com`
4. **lead_tracking_agent** calls `transfer_to_agent(agent_name='sales_assistant_agent')`
5. **sales_assistant_agent** calls `schedule_consultation(lead_email='sam@example.com', when='Tuesday at 10:00')`
6. **sales_assistant_agent** calls `update_lead_status(email='sam@example.com', new_status='Consultation Booked')`
7. **sales_assistant_agent** calls `send_email(body='Hi Sam,\\n\\nYour consultation is booked for Tuesday at 10:00. Looking forward to speaking with you!\\n\\nBest regards,\\nExample Academy', subject='Consultation Confirmation - Example Academy', to='sam@example.com')`
8. **sales_assistant_agent** gets back `sam@example.com is now Consultation Scheduled`
9. **sales_assistant_agent** gets back `Unknown stage. Use one of: New Lead, Contacted, Webinar Registered, Consultation Scheduled, Consultation Completed, Enrolled, Not Interested`
10. **sales_assistant_agent** gets back `Email to sam@example.com is in the local outbox`
11. **sales_assistant_agent** calls `update_lead_status(email='sam@example.com', new_status='Consultation Scheduled')`
12. **sales_assistant_agent** gets back `sam@example.com is now Consultation Scheduled`
13. **sales_assistant_agent** says: Sam has already been added as a lead from Instagram. Here is what was done next: 1. **Booked a consultation:** Scheduled for Tuesday at 10:00 for sam@example.com. 2. **Updated lead status:** Moved Sam's status to "Consultation Scheduled". 3. **Sent confirmation email:** Sent an email to sam@example.com confirming the consultation time.

## What was left at the end

- Leads: `[{'name': 'Sam Example', 'email': 'sam@example.com', 'source': 'Instagram', 'interest': 'the course', 'status': 'Consultation Scheduled'}]`
- Booked calls: `[{'email': 'sam@example.com', 'when': 'Tuesday at 10:00'}]`
- Emails in the local outbox: `[{'to': 'sam@example.com', 'subject': 'Consultation Confirmation - Example Academy', 'body': 'Hi Sam,\\n\\nYour consultation is booked for Tuesday at 10:00. Looking forward to speaking with you!\\n\\nBest regards,\\nExample Academy'}]`

6 model calls, 8,940 tokens in, 346 tokens out, 22 seconds.
