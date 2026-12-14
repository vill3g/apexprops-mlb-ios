"""
Credit Universe Dispute Export and Template Helper.
Provides structured CFPB submission text, Section 609 certified dispute letters,
and simulated FICO trajectory projections.
"""

from typing import Dict, Any, List

DISPUTE_PACKAGES: Dict[str, Dict[str, Any]] = {
    "midland": {
        "creditor": "Midland Credit Management, Inc.",
        "accounts": "32448**** (Celtic Bank) / 32534**** (The Bank of Missouri)",
        "bureaus": ["Equifax", "Experian", "TransUnion"],
        "statutes": ["15 U.S.C. § 1692e(2)(A)", "15 U.S.C. § 1692e(8)", "15 U.S.C. § 1681s-2(b)", "15 U.S.C. § 1681c"],
        "issue_type": "Unlawful Factoring Company Coding & DOFD Conflict",
        "cfpb_complaint_text": (
            "I am filing this formal complaint against Midland Credit Management, Inc. (and parent company Encore Capital Group, Inc.) "
            "regarding Account # 32448**** (Original Creditor: Celtic Bank, $604) and Account # 32534**** (Original Creditor: The Bank of Missouri, $711) "
            "for deceptive reporting, unlawful re-aging, and mischaracterizing the legal status of debts in violation of the FDCPA "
            "(15 U.S.C. § 1692e(2)(A), § 1692e(8)), the FCRA (15 U.S.C. § 1681s-2(a)-(b)), and Midland's ongoing CFPB Consent Order obligations.\n\n"
            "1. Unlawful 'Factoring Company Account' Classification (TransUnion File # 419131432, Page 4, Lines 800 & 837):\n"
            "On TransUnion, Midland explicitly furnishes both accounts under 'Account Type: Open Account' and 'Loan Type: FACTORING COMPANY ACCOUNT'. "
            "Midland is a third-party debt buyer purchasing defaulted consumer credit card debts. Midland does not factor commercial accounts receivable. "
            "Under Metro 2® guidelines and federal law, classifying a third-party debt collection as an open factoring line deceptively manipulates "
            "scoring algorithms to severely depress consumer scores. This violates 15 U.S.C. § 1692e(2)(A).\n\n"
            "2. Contradictory Obsolescence & DOFD Calculations (15 U.S.C. § 1681c):\n"
            "Equifax discloses DOFD as 03/15/2023 & 04/24/2023. TransUnion reports estimated removal as Feb/Mar 2030, while Experian reports Dec 2029/Jan 2030. "
            "Midland has furnished conflicting DOFD timelines extending obsolescence on TransUnion by two months.\n\n"
            "3. Failure to Furnish Mandatory Dispute Notice on Equifax (15 U.S.C. § 1681s-2(a)(3)).\n\n"
            "DESIRED RESOLUTION: Immediate and permanent deletion of Account # 32448**** and Account # 32534**** from TransUnion, Experian, and Equifax."
        ),
        "letter_609_text": (
            "SENT VIA CERTIFIED MAIL RETURN RECEIPT REQUESTED\n\n"
            "To: Midland Credit Management / Legal & Compliance Dept\n"
            "Date: November 10, 2026\n"
            "Consumer: Orville R. Graham\n"
            "Re: Formal Notice of Dispute & Demand for Validation under FCRA § 609 (15 U.S.C. § 1681g) and FDCPA (15 U.S.C. § 1692g)\n\n"
            "Accounts in Dispute:\n"
            "- MCM Account # 32448**** ($604, Orig. Creditor: Celtic Bank)\n"
            "- MCM Account # 32534**** ($711, Orig. Creditor: The Bank of Missouri)\n\n"
            "DEMAND FOR SUBSTANTIATION:\n"
            "1. Proof of complete Chain of Title and Assignment Contract from the original creditors.\n"
            "2. The original signed cardholder agreement and complete itemized billing statements from $0 to charge-off.\n"
            "3. Immediate explanation as to why these non-commercial accounts are furnished to TransUnion as 'FACTORING COMPANY ACCOUNTS' in direct violation of 15 U.S.C. § 1692e(2)(A).\n\n"
            "If complete documentary verification cannot be provided within thirty (30) days, you must immediately delete both tradelines from Equifax, Experian, and TransUnion."
        )
    },
    "kikoff": {
        "creditor": "Kikoff Lending LLC",
        "accounts": "CL3LSU**** / CL3LSUXXXX",
        "bureaus": ["Equifax", "Experian", "TransUnion"],
        "statutes": ["15 U.S.C. § 1681s-2(a)(1)(A)", "15 U.S.C. § 1681s-2(b)", "15 U.S.C. § 1681e(b)"],
        "issue_type": "Irreconcilable Multi-Bureau Payment Ledger Corruption",
        "cfpb_complaint_text": (
            "I am filing this formal complaint against Kikoff Lending LLC regarding Account # CL3LSU**** for furnishing patently contradictory, "
            "mutually exclusive, and factually inaccurate payment histories across the three major consumer reporting agencies in violation of "
            "15 U.S.C. § 1681s-2(a)(1)(A), 15 U.S.C. § 1681s-2(b), and 15 U.S.C. § 1681e(b).\n\n"
            "1. TransUnion (File # 419131432, Page 4): Kikoff reports 'Pay Status: Current Account' with 100% 'OK' on-time payment history for every single month from 2024 through October 2026 with ZERO late payments, reporting $0 balance.\n"
            "2. Experian (Report # 2186-4865-42, Pages 14-15): Reports 5 late payment markers (30 days late June 2023, On-Time July 2023, 30 days late Oct 2023, 60 days late Nov 2023, 90 days late Dec 2023, 120 days late Jan 2024, On-Time Feb 2024).\n"
            "3. Equifax (Confirmation # 6311550956, Page 5): Directly contradicts BOTH TransUnion and Experian with different late progressions (On-time June 2023, 30 late July 2023, On-time Oct 2023, 30 late Nov 2023, 60 late Dec 2023, 90 late Jan 2024, 120 late Feb 2024).\n\n"
            "It is a factual and chronological impossibility for the same $60-highest-balance tradeline to simultaneously have 0 lates on TU while having contradictory late months on EX and EQ.\n\n"
            "DESIRED RESOLUTION: Kikoff Lending LLC must immediately align Experian and Equifax to match TransUnion's 100% On-Time (zero late payments) record, or delete the tradeline completely."
        ),
        "letter_609_text": (
            "SENT VIA CERTIFIED MAIL RETURN RECEIPT REQUESTED\n\n"
            "To: Kikoff Lending LLC / Legal Compliance Department\n"
            "Date: November 10, 2026\n"
            "Consumer: Orville R. Graham\n"
            "Re: Formal Demand for Immediate Ledger Reconciliation or Tradeline Deletion (15 U.S.C. § 1681s-2(b))\n\n"
            "Account: CL3LSU****\n\n"
            "Your firm has furnished mutually contradictory payment records to TransUnion, Experian, and Equifax. "
            "TransUnion confirms 100% on-time payments, while Experian and Equifax display erratic, misaligned delinquency strings for the same months. "
            "You are hereby given formal notice to either certify TransUnion's 100% on-time payment history across all three bureaus or execute a complete deletion."
        )
    },
    "kashable": {
        "creditor": "Kashable LLC",
        "accounts": "2261** / *6172",
        "bureaus": ["Equifax", "Experian", "TransUnion"],
        "statutes": ["15 U.S.C. § 1681s-2(a)(5)", "15 U.S.C. § 1681c"],
        "issue_type": "Conflicting Date of First Delinquency (4-Month Variance)",
        "cfpb_complaint_text": (
            "I am filing this formal complaint against Kashable LLC regarding Account # 2261** / *6172 ($3,435 past due) for furnishing conflicting "
            "Dates of First Delinquency (DOFD) resulting in three distinct statutory obsolescence timelines in violation of 15 U.S.C. § 1681c and 15 U.S.C. § 1681s-2(a)(5).\n\n"
            "1. Equifax reports: 'Date of 1st Delinquency: 05/26/2023'.\n"
            "2. TransUnion reports: 'Estimated month and year this item will be removed: 04/2030' (calculating DOFD as Oct 2023).\n"
            "3. Experian reports: Scheduled for removal by Jan 2030 (calculating DOFD as July 2023).\n\n"
            "Under 15 U.S.C. § 1681s-2(a)(5), Kashable is legally mandated to report one uniform, unalterable DOFD to all bureaus within 90 days of delinquency.\n\n"
            "DESIRED RESOLUTION: Immediate and permanent deletion of Account # 2261** across all three repositories due to conflicting DOFD reporting and statutory obsolescence manipulation."
        ),
        "letter_609_text": (
            "SENT VIA CERTIFIED MAIL RETURN RECEIPT REQUESTED\n\n"
            "To: Kashable LLC / Compliance & Dispute Operations\n"
            "Date: November 10, 2026\n"
            "Consumer: Orville R. Graham\n"
            "Re: Notice of Non-Compliance: Conflicting DOFD & Obsolescence Clocks (15 U.S.C. § 1681s-2(a)(5))\n\n"
            "Account: 2261** / *6172\n\n"
            "Your reporting contains a 4-month discrepancy in the Date of First Delinquency between Experian, TransUnion, and Equifax. "
            "Federal law does not permit multiple simultaneous obsolescence timelines. Demand is made for immediate deletion or alignment with the earliest recorded DOFD."
        )
    },
    "credit_one": {
        "creditor": "Credit One Bank, N.A.",
        "accounts": "4447962548 / *3572",
        "bureaus": ["Equifax"],
        "statutes": ["15 U.S.C. § 1681s-2(a)-(b)", "15 U.S.C. § 1681e(b)"],
        "issue_type": "Zombie Account Reporting (37 Months Reviewed Post-Closure)",
        "cfpb_complaint_text": (
            "I am filing this formal complaint against Credit One Bank, N.A. regarding Account # 4447962548 for reporting zombie account activity "
            "and re-aging status review dates for over three years after account closure in violation of 15 U.S.C. § 1681s-2(a)-(b) and 15 U.S.C. § 1681e(b).\n\n"
            "Equifax explicitly discloses: 'Date Closed: 11/05/2021' and 'Date of Last Payment: 05/05/2022' ($0 balance). TransUnion confirms closure on 11/05/2021 with reporting frozen at 05/05/2022. "
            "However, Credit One continued reporting active monthly review updates to Equifax through January 3, 2025 ('Months Reviewed: 37'). "
            "Re-aging the reporting date to 2025 on a 2021-closed account unlawfully deceives scoring algorithms.\n\n"
            "DESIRED RESOLUTION: Freeze historical reporting date to May 2022, prune all post-closure review dates, or permanently delete the tradeline from Equifax."
        ),
        "letter_609_text": (
            "SENT VIA CERTIFIED MAIL RETURN RECEIPT REQUESTED\n\n"
            "To: Credit One Bank, N.A. / Regulatory Dispute Resolution\n"
            "Date: November 10, 2026\n"
            "Consumer: Orville R. Graham\n"
            "Re: Formal Demand to Cease Zombie Reporting & Re-Aging on Closed Account (15 U.S.C. § 1681s-2(b))\n\n"
            "Account: 4447962548\n\n"
            "This account was closed on November 5, 2021 and paid to $0 on May 5, 2022. "
            "Your firm has continued actively furnishing monthly review cycles to Equifax through 2025. "
            "Demand is made to immediately cease furnishing post-closure review dates or delete the tradeline entirely."
        )
    },
    "jefferson": {
        "creditor": "Jefferson Capital Systems, LLC",
        "accounts": "431112XXXXXXX",
        "bureaus": ["Experian"],
        "statutes": ["15 U.S.C. § 1681s-2(a)(5)", "15 U.S.C. § 1692e(8)"],
        "issue_type": "Ghost Collection ($917 Verizon) Missing DOFD on Experian",
        "cfpb_complaint_text": (
            "I am filing this formal complaint against Jefferson Capital Systems, LLC regarding Account # 431112XXXXXXX (Original Creditor: Verizon Wireless, $917). "
            "This collection appears exclusively on Experian as a 'ghost collection' without any Date of First Delinquency (DOFD) disclosed and was updated as recently as August 2026. "
            "Neither TransUnion nor Equifax report this collection. Failure to provide a verifiable DOFD prevents calculation of the 7-year statutory obsolescence period under 15 U.S.C. § 1681c.\n\n"
            "DESIRED RESOLUTION: Immediate and permanent deletion of this unverified collection tradeline from Experian."
        ),
        "letter_609_text": (
            "SENT VIA CERTIFIED MAIL RETURN RECEIPT REQUESTED\n\n"
            "To: Jefferson Capital Systems, LLC / Dispute Processing\n"
            "Date: November 10, 2026\n"
            "Consumer: Orville R. Graham\n"
            "Re: Formal Demand for Debt Validation & Obsolescence Date Verification (15 U.S.C. § 1681s-2(a)(5))\n\n"
            "Account: 431112XXXXXXX ($917 Verizon Wireless)\n\n"
            "This alleged account is furnished solely to Experian with no valid Date of First Delinquency. "
            "Provide complete accounting, original billing documentation, and certified DOFD from Verizon within 30 days or delete the collection immediately."
        )
    },
    "discover": {
        "creditor": "Discover Bank",
        "accounts": "601101... (*7347 / 6011010951)",
        "bureaus": ["Equifax", "Experian", "TransUnion"],
        "statutes": ["15 U.S.C. § 1681s-2", "12 C.F.R. § 1026.56", "15 U.S.C. § 1681c", "15 U.S.C. § 1681e(b)"],
        "issue_type": "Chronological Impossibility, Removal Date Conflict & CARD Act Over-limit Inflation",
        "cfpb_complaint_text": (
            "I am filing this complaint against Discover Bank because they are reporting contradictory, impossible dates and inflated balances on my credit reports across TransUnion, Experian, and Equifax.\n\n"
            "When I pulled and reviewed my official annual credit disclosures, I found several serious errors that make no sense:\n\n"
            "1. The account dates are chronologically impossible.\n"
            "On my TransUnion disclosure, Discover reports that this account was closed on March 7, 2023 ('Date Closed: 03/07/2023') while it was in good standing. But right underneath that, they claim my Date of First Delinquency was May 27, 2023, and they show late payments starting in June 2023. An account that was already closed in March cannot suddenly start going delinquent two months later in May.\n\n"
            "2. Conflicting legal removal dates across bureaus.\n"
            "Both Experian and TransUnion list the exact same first delinquency date (05/27/2023), but they give two completely different removal dates. Experian says the account will be deleted in February 2030, while TransUnion says it will remain until April 2030.\n\n"
            "3. The balance is more than double my credit limit.\n"
            "My credit limit on this card was $500. Yet Discover is reporting a charged-off balance of $1,035, and a high balance of $1,049. Under 12 CFR 1026.56, banks cannot assess over-limit fees without affirmative opt-in consent.\n\n"
            "4. Unexplained balance changes with no payments.\n"
            "TransUnion history reports $1,043 from Dec 2024 to Apr 2025, then dropping to $1,035 in May 2025 with $0 payments logged.\n\n"
            "DESIRED RESOLUTION: Immediate permanent deletion of this Discover Bank tradeline across TransUnion, Experian, and Equifax."
        ),
        "letter_609_text": (
            "SENT VIA CERTIFIED MAIL RETURN RECEIPT REQUESTED\n\n"
            "To: Discover Bank / Regulatory Compliance & Dispute Resolution\n"
            "Date: November 17, 2026\n"
            "Consumer: Orville R. Graham\n"
            "Re: Notice of Severe Reporting Defects & Demand for Deletion (Acct # 601101... / *7347)\n\n"
            "Notice of Formal Dispute:\n"
            "1. TransUnion records state Date Closed as 03/07/2023 while DOFD is reported as 05/27/2023. A closed account cannot transition into progressive delinquency.\n"
            "2. Experian reports legal removal in Feb 2030 while TransUnion reports April 2030 for identical delinquency dates.\n"
            "3. Balance of $1,035 on a $500 limit violates Regulation Z § 1026.56 absent affirmative opt-in agreement.\n\n"
            "Demand: Immediately delete this tradeline across Equifax, Experian, and TransUnion."
        )
    },
    "synchrony": {
        "creditor": "Synchrony Bank",
        "accounts": "604578... (*4541 / 6045781254 26****)",
        "bureaus": ["Equifax", "Experian", "TransUnion"],
        "statutes": ["15 U.S.C. § 1681s-2", "15 U.S.C. § 1681e(b)", "12 C.F.R. § 1022.42"],
        "issue_type": "Secured Collateral Offset Failure & Conflicting Statuses on $0 Paid Line",
        "cfpb_complaint_text": (
            "I am filing this complaint against Synchrony Bank regarding my Amazon Secured Card account because they are reporting contradictory statuses and improper charge-off markers across TransUnion, Experian, and Equifax on an account that has a zero balance and was backed by cash collateral.\n\n"
            "1. Improper handling of secured deposit and failure to mitigate:\n"
            "This was a secured credit card where I provided an upfront $250 cash security deposit. Synchrony was required to offset the balance directly against cash collateral upon default, rather than reporting an unmitigated charge-off.\n\n"
            "2. Contradictory account statuses across credit bureaus:\n"
            "TransUnion reports 'Account paid in Full was a Charge-off' ($0 balance). Experian reports 'Paid, Closed. $147 written off'. Equifax lists the primary status as 'Status: Charge Off' without showing paid in full.\n\n"
            "3. Continued rolling charge-off markers on a settled account:\n"
            "Reporting repetitive monthly CO marks on an account resolved to $0 balance artificially depresses scores.\n\n"
            "DESIRED RESOLUTION: Permanent deletion of the SYNCB/Amazon Secured tradeline across TransUnion, Experian, and Equifax."
        ),
        "letter_609_text": (
            "SENT VIA CERTIFIED MAIL RETURN RECEIPT REQUESTED\n\n"
            "To: Synchrony Bank / Credit Bureau Reporting & Compliance\n"
            "Date: November 17, 2026\n"
            "Consumer: Orville R. Graham\n"
            "Re: Formal Dispute & Demand for Tradeline Deletion (Acct # 604578... / *4541)\n\n"
            "Dispute Grounds:\n"
            "1. Failure to properly liquidate cash security deposit ($250 collateral) to satisfy account upon closure.\n"
            "2. Cross-bureau status conflict: TransUnion shows paid in full, Equifax shows open Charge Off.\n"
            "3. Repetitive post-settlement CO markers on a zero balance.\n\n"
            "Demand: Delete the tradeline from all credit bureaus immediately."
        )
    },
}

def get_dispute_package(key: str) -> Dict[str, Any]:
    """Retrieve full complaint and letter text for a specific creditor."""
    k = key.lower().replace("-", "_").replace(" ", "_")
    return DISPUTE_PACKAGES.get(k, {})

def calculate_god_tier_simulation(
    base_scores: Dict[str, int],
    remove_midland: bool = True,
    correct_kikoff: bool = True,
    remove_jefferson: bool = True,
    remove_kashable: bool = False,
    lock_utilization_1pct: bool = True,
    add_authorized_user: bool = True
) -> Dict[str, Any]:
    """
    Simulate progressive FICO/VantageScore impact towards God-Tier 800+.
    Ground truth base: Equifax 556, Experian 507, TransUnion 561 (Avg: 541).
    """
    eq = base_scores.get("Equifax", 556)
    ex = base_scores.get("Experian", 507)
    tu = base_scores.get("TransUnion", 561)
    
    delta_eq, delta_ex, delta_tu = 0, 0, 0
    milestones: List[Dict[str, Any]] = []

    # 1. Midland Removal (2 Collections, $1,315 debt purged)
    if remove_midland:
        d_eq, d_ex, d_tu = 48, 55, 52
        delta_eq += d_eq; delta_ex += d_ex; delta_tu += d_tu
        milestones.append({
            "step": "Midland Collections Purge (2 Accounts, $1,315)",
            "impact": "+50 to +55 pts",
            "reason": "Eliminates 2 major third-party collections and deceptive Factoring Company Open Account tag."
        })

    # 2. Kikoff 5 Late Payments Correction (Reconcile to 0 lates)
    if correct_kikoff:
        d_eq, d_ex, d_tu = 40, 48, 0 # TU already had 0 lates
        delta_eq += d_eq; delta_ex += d_ex; delta_tu += d_tu
        milestones.append({
            "step": "Kikoff 5-Late String Removal (Reconciled to TU 100% On-Time)",
            "impact": "+40 to +48 pts on EX & EQ",
            "reason": "Clears 5 delinquent payment markers (up to 120 days late) on recent 2023-2024 history."
        })

    # 3. Jefferson Capital Ghost Collection Purge ($917 Verizon on EX only)
    if remove_jefferson:
        d_eq, d_ex, d_tu = 0, 38, 0
        delta_eq += d_eq; delta_ex += d_ex; delta_tu += d_tu
        milestones.append({
            "step": "Jefferson Capital Ghost Collection Removal (EX Sole Reporting)",
            "impact": "+38 pts on Experian",
            "reason": "Purges sole ghost collection on Experian, instantly closing gap between EX (507) and TU (561)."
        })

    # 4. Kashable Delinquent Installment Loan Removal ($3,435)
    if remove_kashable:
        d_eq, d_ex, d_tu = 35, 35, 35
        delta_eq += d_eq; delta_ex += d_ex; delta_tu += d_tu
        milestones.append({
            "step": "Kashable $3,435 Delinquent Installment Settlement/Deletion",
            "impact": "+35 pts across all bureaus",
            "reason": "Removes major past-due balance and active derogatory charge marker."
        })

    # 5. AZEO Revolving Utilization Lockdown (< 2% balance)
    if lock_utilization_1pct:
        d_eq, d_ex, d_tu = 30, 32, 28
        delta_eq += d_eq; delta_ex += d_ex; delta_tu += d_tu
        milestones.append({
            "step": "AZEO Revolving Utilization Lockdown (< 2% Balance)",
            "impact": "+28 to +32 pts",
            "reason": "Maximizes the 30% FICO amounts owed category via All-Zero-Except-One algorithm trick."
        })

    # 6. Seasoned Authorized User (AU) Tradeline Injection ($15k+ Limit, 5+ Yrs History)
    if add_authorized_user:
        d_eq, d_ex, d_tu = 42, 45, 40
        delta_eq += d_eq; delta_ex += d_ex; delta_tu += d_tu
        milestones.append({
            "step": "Seasoned Prime Tradeline Injection ($15k Limit, 5+ Yrs Seasoning)",
            "impact": "+40 to +45 pts",
            "reason": "Instantly lowers overall credit utilization, thickens thin file, and expands average age of accounts (AAoA)."
        })

    proj_eq = min(850, eq + delta_eq)
    proj_ex = min(850, ex + delta_ex)
    proj_tu = min(850, tu + delta_tu)
    proj_avg = round((proj_eq + proj_ex + proj_tu) / 3)

    # Determine Tier
    if proj_avg >= 800:
        tier_label = "GOD TIER // TITAN 800+"
        tier_badge = "GOD_TIER"
        tier_color = "#39ff9f"
    elif proj_avg >= 740:
        tier_label = "TIER 1 PRIME (EXCELLENT)"
        tier_badge = "TIER_1_PRIME"
        tier_color = "#22d3ee"
    elif proj_avg >= 670:
        tier_label = "TIER 2 NEAR PRIME (GOOD)"
        tier_badge = "TIER_2_NEAR_PRIME"
        tier_color = "#38bdf8"
    else:
        tier_label = "BUILDING / ACCELERATING"
        tier_badge = "BUILDING"
        tier_color = "#f59e0b"

    return {
        "current_scores": {"Equifax": eq, "Experian": ex, "TransUnion": tu, "Average": round((eq+ex+tu)/3)},
        "projected_scores": {"Equifax": proj_eq, "Experian": proj_ex, "TransUnion": proj_tu, "Average": proj_avg},
        "points_gained": proj_avg - round((eq+ex+tu)/3),
        "target_remaining": max(0, 800 - proj_avg),
        "tier_label": tier_label,
        "tier_badge": tier_badge,
        "tier_color": tier_color,
        "milestones": milestones
    }
