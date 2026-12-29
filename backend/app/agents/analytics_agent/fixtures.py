"""Deterministic, clearly fictional synthetic Analytics CSV fixtures.

Used by both the Admin Testing & QA console and ``scripts/generate_test_fixtures.py``.
Never contains real customer data or overwrites user uploads.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SyntheticDatasetFixture:
    filename: str
    title: str
    description: str
    row_count: int
    suggested_questions: tuple[str, ...]
    csv_content: str


SYNTHETIC_ANALYTICS_FIXTURES: tuple[SyntheticDatasetFixture, ...] = (
    SyntheticDatasetFixture(
        filename="sales_demo.csv",
        title="Sales Demo (H1 2026 — with edge cases)",
        description=(
            "Fictional B2B electronics orders with revenue, profit, units, region, "
            "product, plus intentional missing values and a duplicate row."
        ),
        row_count=16,
        suggested_questions=(
            "Summarize the dataset.",
            "Identify missing values.",
            "What is the total revenue, profit, and units sold?",
            "Which product generated the highest revenue?",
            "Compare revenue across different regions.",
        ),
        csv_content=(
            "order_id,order_date,product,category,region,customer_segment,units_sold,revenue,profit\n"
            "ORD-1001,2026-01-05,NovaBook Pro 14,Laptops,North,Enterprise,12,18000,4500\n"
            "ORD-1002,2026-01-14,NovaDock USB-C,Accessories,West,SMB,30,4500,1350\n"
            "ORD-1003,2026-01-22,NovaScreen 27,Monitors,South,Enterprise,20,7000,1750\n"
            "ORD-1004,2026-02-03,NovaBook Air 13,Laptops,East,SMB,15,16500,3900\n"
            "ORD-1005,2026-02-11,NovaServer Mini,Servers,North,Enterprise,4,22000,6600\n"
            "ORD-1006,2026-02-19,NovaDock USB-C,Accessories,South,Consumer,18,2700,810\n"
            "ORD-1007,2026-03-04,NovaBook Pro 14,Laptops,West,Enterprise,10,15000,3750\n"
            "ORD-1008,2026-03-16,NovaScreen 27,Monitors,East,SMB,,5250,1310\n"
            "ORD-1009,2026-03-27,NovaServer Mini,Servers,North,Enterprise,3,16500,4950\n"
            "ORD-1010,2026-04-08,NovaBook Air 13,Laptops,South,SMB,14,15400,3690\n"
            "ORD-1011,2026-04-17,NovaDock USB-C,Accessories,East,Consumer,25,3750,\n"
            "ORD-1012,2026-04-28,NovaScreen 27,Monitors,North,Enterprise,16,5600,1400\n"
            "ORD-1013,2026-05-06,NovaBook Pro 14,Laptops,South,Enterprise,8,12000,3000\n"
            "ORD-1014,2026-05-19,NovaServer Mini,Servers,West,Enterprise,5,27500,8250\n"
            "ORD-1015,2026-06-09,NovaBook Air 13,Laptops,North,SMB,11,12100,2900\n"
            "ORD-1015,2026-06-09,NovaBook Air 13,Laptops,North,SMB,11,12100,2900\n"
        ),
    ),
    SyntheticDatasetFixture(
        filename="monthly_revenue.csv",
        title="Monthly Revenue Trend (12 Months)",
        description="Clean monthly revenue, ad spend, and order counts for time-series and correlation checks.",
        row_count=12,
        suggested_questions=(
            "Show monthly revenue trends as a line chart.",
            "Show the relationship between ad_spend and revenue.",
            "Find unusual changes in revenue.",
        ),
        csv_content=(
            "month,orders,ad_spend,revenue,gross_margin_pct\n"
            "2025-07-01,112,8200,54000,31.2\n"
            "2025-08-01,118,8600,57500,31.8\n"
            "2025-09-01,124,9100,61200,32.0\n"
            "2025-10-01,139,10400,69800,32.5\n"
            "2025-11-01,168,12900,84200,33.1\n"
            "2025-12-01,210,16200,108500,34.4\n"
            "2026-01-01,131,9400,63900,31.5\n"
            "2026-02-01,135,9800,66100,31.9\n"
            "2026-03-01,149,11200,74800,32.7\n"
            "2026-04-01,142,10700,71300,32.4\n"
            "2026-05-01,158,11900,79600,33.0\n"
            "2026-06-01,171,13100,88400,33.6\n"
        ),
    ),
    SyntheticDatasetFixture(
        filename="regional_performance.csv",
        title="Regional Performance Comparison",
        description="Fictional quarterly revenue, target, return count, and NPS by sales region.",
        row_count=12,
        suggested_questions=(
            "Which region has the highest total revenue?",
            "Compare revenue across regions.",
            "Show the average order value or average nps by region.",
        ),
        csv_content=(
            "quarter,region,orders,revenue,target,returns,nps\n"
            "2025-Q3,North,210,118000,110000,6,64\n"
            "2025-Q3,South,165,86500,90000,8,58\n"
            "2025-Q3,East,140,74200,75000,4,61\n"
            "2025-Q3,West,188,104900,98000,5,67\n"
            "2025-Q4,North,245,142500,130000,7,68\n"
            "2025-Q4,South,192,101200,102000,9,60\n"
            "2025-Q4,East,158,85600,84000,3,63\n"
            "2025-Q4,West,220,126800,118000,6,70\n"
            "2026-Q1,North,228,131400,125000,5,69\n"
            "2026-Q1,South,176,92800,95000,7,59\n"
            "2026-Q1,East,151,81300,82000,4,62\n"
            "2026-Q1,West,204,117600,112000,5,68\n"
        ),
    ),
    SyntheticDatasetFixture(
        filename="customer_orders.csv",
        title="Customer Orders & Segment Breakdown",
        description="Fictional customer order records with segments, payment method, and missing notes.",
        row_count=12,
        suggested_questions=(
            "Show distinct value counts for payment_method.",
            "Show the top five products by revenue.",
            "What is the average order value?",
        ),
        csv_content=(
            "order_id,order_date,customer_code,segment,product,payment_method,order_value,discount_pct\n"
            "CO-501,2026-01-09,CUST-01,Enterprise,NovaBook Pro 14,Invoice,15000,5\n"
            "CO-502,2026-01-18,CUST-02,SMB,NovaScreen 27,Card,3500,0\n"
            "CO-503,2026-02-02,CUST-03,Enterprise,NovaServer Mini,Wire,22000,8\n"
            "CO-504,2026-02-15,CUST-04,Consumer,NovaDock USB-C,Card,900,0\n"
            "CO-505,2026-03-01,CUST-01,Enterprise,NovaBook Pro 14,Invoice,18000,6\n"
            "CO-506,2026-03-11,CUST-05,SMB,NovaBook Air 13,Card,6600,2\n"
            "CO-507,2026-03-22,CUST-06,Enterprise,NovaScreen 27,Invoice,10500,4\n"
            "CO-508,2026-04-04,CUST-02,SMB,NovaDock USB-C,Card,1800,0\n"
            "CO-509,2026-04-19,CUST-07,Enterprise,NovaServer Mini,Wire,27500,10\n"
            "CO-510,2026-05-03,CUST-04,Consumer,NovaBook Air 13,Card,2200,0\n"
            "CO-511,2026-05-20,CUST-08,SMB,NovaScreen 27,Invoice,4900,3\n"
            "CO-512,2026-06-07,CUST-03,Enterprise,NovaBook Pro 14,Wire,24000,7\n"
        ),
    ),
)
