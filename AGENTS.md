# NectarDesk – Project Instructions

## Project Overview

NectarDesk is an AI-powered Customer Support Ticket Management System being developed for the Nectar Software Engineer Internship assessment.

The application must support four roles:
- Customer
- Support Agent
- Team Lead
- Admin

The objective is to build a complete, reliable, secure and maintainable full-stack application.

## Technology Stack

Frontend:
- React
- Vite
- JavaScript
- Tailwind CSS
- React Router
- Axios
- Recharts

Backend:
- Python
- FastAPI
- SQLAlchemy 2
- Pydantic
- PostgreSQL
- Alembic

Security:
- JWT authentication
- Argon2 password hashing
- Backend role-based authorization

AI:
- scikit-learn
- TF-IDF
- Cosine similarity
- Lightweight sentiment analysis
- Local inference and fallback support

Testing:
- Pytest
- Vitest

Infrastructure:
- Docker Compose
- Git and GitHub

## Development Rules

1. Build the application incrementally.
2. Do not generate the entire project in one attempt.
3. Follow modular architecture and separation of concerns.
4. Keep business logic in backend service modules.
5. Validate inputs on the server.
6. Enforce permissions on the backend.
7. Never expose credentials or API keys.
8. Use database transactions where necessary.
9. Write tests for important business logic.
10. Avoid unnecessary dependencies and abstractions.
11. Do not introduce additional technologies without explaining the reason.
12. Do not modify unrelated files.

## AI Assistant Behaviour

Act as a senior software engineer and technical mentor.

Before implementing a module:

1. Explain its purpose.
2. Propose the implementation.
3. Identify files to be created or modified.
4. Explain technical decisions.
5. Identify edge cases.
6. Wait for my approval.

After implementing:

1. Explain each important file.
2. Explain functions and classes.
3. Explain inputs and outputs.
4. Explain database interactions.
5. Run relevant tests.
6. Report actual test results.
7. Explain possible interview questions.

## Code Quality

- Use meaningful names.
- Avoid duplicated logic.
- Keep functions focused.
- Handle errors properly.
- Follow secure coding practices.
- Maintain consistent API responses.
- Write maintainable code.

## Important Restrictions

- Never implement unapproved features.
- Never replace working code without justification.
- Never skip tests.
- Never invent test results.
- Never commit code without my approval.
- Never deploy without my approval.
- Never change the approved architecture without discussion.

## Working Principle

Follow this development cycle:

Plan → Discuss → Approve → Implement → Understand → Test → Review → Commit.

The developer must understand and be able to explain every important part of the application.