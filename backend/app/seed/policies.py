"""Fictional company policy documents. All names, numbers and rules are invented for this demo."""

COMMON_DOCS = [
    ("Identity Verification Policy", "policy", """# Identity verification
Before changing any account detail (email address, password, phone number or shipping address) the agent
must verify the customer's identity. Accepted verification: a one-time code sent to the registered phone,
or answering the security question. Never change account details before verification is complete.

# Escalation
If verification fails twice, escalate to the security team and do not make changes."""),
    ("Customer Data Privacy Policy", "policy", """# Personal data
Agents must never read out or write full payment card numbers. Only the last four digits may be referenced.
Agents must never share another customer's personal data such as name, address, email or order details.

# Data requests
Requests to export or delete personal data are handled by the privacy team within 30 days."""),
    ("Communication Standards", "policy", """# Tone
Agents are polite, patient and professional. Apologize when the company made a mistake. Never blame the
customer or use dismissive language.

# Closing
Summarize the resolution and confirm the customer has no further questions."""),
]

INDUSTRY_DOCS = {
    "retail": [
        ("Refund Policy", "refund", """# Refund window
Customers can request a full refund within 30 days of delivery. Items must be unused and in original
packaging. After 30 days, only store credit may be offered, and only with supervisor approval.

# Refund processing
Approved refunds are returned to the original payment method within 5 business days.

# Non-refundable items
Gift cards and final-sale clearance items are non-refundable."""),
        ("Shipping Policy", "policy", """# Delivery times
Standard shipping takes 5 business days. Express shipping takes 2 business days.

# Shipping costs
Standard shipping is free on orders over $50. Express shipping costs $15.

# Lost packages
If tracking shows no movement for 10 days, the agent may open a lost-package claim and reship the order."""),
        ("Product Warranty", "product", """# Warranty coverage
All electronics carry a 1 year limited warranty covering manufacturing defects. Accidental damage is not
covered.

# Warranty claims
Customers need the order number and a photo of the defect. Replacements ship within 2 business days of
approval."""),
        ("Returns FAQ", "faq", """# Can I return an opened item?
Opened items can be returned within 30 days if they are in resellable condition.

# Who pays for return shipping?
Return shipping is free for defective items. For change-of-mind returns a $6 return fee applies."""),
        ("Loyalty Program FAQ", "faq", """# Points
Members earn 1 point per $1 spent. 100 points equal a $5 reward.

# Expiry
Points expire after 12 months without a purchase."""),
    ],
    "telecom": [
        ("Refund and Billing Policy", "refund", """# Billing disputes
Customers can dispute a charge within 60 days of the invoice date. Approved credits appear on the next
invoice.

# Refunds
Refunds for overcharges are issued within 10 business days. Service fees for completed months are
non-refundable."""),
        ("Contract and Cancellation Policy", "policy", """# Early termination
Cancelling a 24 month contract early costs $20 for each remaining month, capped at $200.

# Cooling-off period
New contracts can be cancelled without a fee within 14 days of activation."""),
        ("Network Outage FAQ", "faq", """# Outage credits
If an outage lasts more than 24 hours, customers receive a credit of $5 per day.

# Reporting
Agents log outages in the network status tool and give the customer a ticket number."""),
        ("Data Plans", "product", """# Plans
The Basic plan includes 10 GB of data for $25 per month. The Unlimited plan costs $55 per month.

# Roaming
Roaming costs $8 per day in partner countries."""),
        ("Device Insurance FAQ", "faq", """# Coverage
Device insurance covers theft and accidental damage for $9 per month. A $79 deductible applies to each
claim."""),
    ],
    "travel": [
        ("Booking Refund Policy", "refund", """# Flexible fares
Flexible fares can be cancelled for a full refund up to 24 hours before departure.

# Saver fares
Saver fares are non-refundable. A change fee of $75 applies to date changes.

# Refund timing
Refunds are returned to the original payment method within 7 business days."""),
        ("Baggage Policy", "policy", """# Allowance
Each passenger may check one bag up to 23 kg. Extra bags cost $40 each way.

# Delayed baggage
Delayed bags are delivered within 3 days. Customers may claim up to $50 per day for essentials."""),
        ("Hotel Booking FAQ", "faq", """# Free cancellation
Hotel bookings marked free cancellation can be cancelled until 48 hours before check-in.

# No-show
No-shows are charged one night."""),
        ("Loyalty Miles Program", "product", """# Earning miles
Members earn 5 miles per $1 on flights. Miles expire after 18 months without activity.

# Status
Gold status requires 40,000 miles in a calendar year."""),
        ("Travel Disruption Policy", "policy", """# Delays
For delays over 3 hours, customers receive a $15 meal voucher.

# Cancellations by the company
If the company cancels a trip, customers can choose a full refund or free rebooking."""),
    ],
}
