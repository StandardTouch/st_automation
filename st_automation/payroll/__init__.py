"""Payroll rules shared by the HR Operations screens.

access       who may do what, and for which company
eligibility  who is payable in a period (the only selection rule)
reconcile    what the documents of a period really say (the only status rule)
drafts       creates draft salary slips without touching loan records
lock         one payroll operation per company at a time
extensions   narrow controller extensions used while the service is running
guards       document events that protect service-managed payroll everywhere
"""
