---
name: expense-calculator
description: Build a personal expense calculator as working code, run it with the user's numbers, and report the result. Use when the user wants to track spending, plan a monthly budget, or see where their money goes.
when_to_use: "track my spending", "monthly budget", "expense calculator", "where does my money go", "build my expense calculator"
inputs: monthly income + what the user spends on (categories and amounts)
outputs: a personal expense calculator as working files + a run report
route: POST /api/v1/agent/run (expense-calculator plan)
mode: agent
---
# Expense Calculator

1. Ask one short question first if income/expenses are missing — monthly
   income and the top 3 spending categories. Never guess the user's numbers.
2. Make it personal to a 19-year-old engineering student: food, travel,
   phone/data, study material, fun — plus a monthly budget view that shows
   where the money goes.
3. Write the working calculator as files in the workspace, run it with the
   user's real numbers, and give a short run report showing it works.
4. Needs a working model to build and run the code. If no model is live,
   say so honestly instead of faking files or a run report.
