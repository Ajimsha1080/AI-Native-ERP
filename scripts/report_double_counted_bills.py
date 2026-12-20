"""Read-only report of PO-linked vendor bills that double-counted Inventory/AP before GRNI.

Never modifies data. Prints findings and proposed correcting journal entries for human review.
"""

import asyncio
from decimal import Decimal
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402
from packages.database.core import AsyncSessionLocal  # noqa: E402
from packages.database.models.erp.accounting import Account, EntryStatus, JournalEntry, JournalLine  # noqa: E402


async def main() -> None:
    async with AsyncSessionLocal() as session:
        je_rows = (
            await session.execute(
                select(JournalEntry, JournalLine, Account)
                .join(JournalLine, JournalLine.entry_id == JournalEntry.id)
                .join(Account, Account.id == JournalLine.account_id)
                .where(
                    JournalEntry.status == EntryStatus.POSTED,
                    JournalEntry.reference.like("vendor_bill:%"),
                    Account.system_role == "inventory",
                    JournalLine.debit > 0,
                )
            )
        ).all()

        if not je_rows:
            print("No double-counted vendor bill inventory postings found.")
            return

        print(f"Found {len(je_rows)} vendor bill posting(s) debiting Inventory directly (READ-ONLY REPORT):\n")
        for je, jl, acct in je_rows:
            amt = Decimal(str(jl.debit))
            print(f"- Entry {je.id} ({je.reference}, date={je.entry_date}, org={je.organization_id}):")
            print(f"    Debited {acct.code} {acct.name} ({acct.currency}) {amt:.2f}")
            print("    Proposed correcting entry (do NOT auto-apply):")
            print(f"      Debit  2100 Goods received not invoiced ({acct.currency}) {amt:.2f}")
            print(f"      Credit 1200 Inventory                   ({acct.currency}) {amt:.2f}\n")


if __name__ == "__main__":
    asyncio.run(main())
