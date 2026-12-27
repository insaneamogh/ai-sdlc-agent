"""What well-known packages are for, in one line each, and which names mean what in a project."""

import sys
from typing import Dict, NamedTuple, Optional

STDLIB = {
    "python": set(sys.stdlib_module_names),
    "node": set(
        "assert async_hooks buffer child_process cluster console constants crypto dgram diagnostics_channel dns domain events fs http http2 "
        "https inspector module net os path perf_hooks process punycode querystring readline repl sqlite stream string_decoder sys test "
        "timers tls tty url util v8 vm wasi worker_threads zlib".split()
    ),
}


class Package(NamedTuple):
    what: str
    role: str = ""  # web, ui, data, test, model, tool


def _table(text: str) -> Dict[str, Package]:
    found = {}
    for line in text.strip().split("\n"):
        names, role, what = (part.strip() for part in line.split("|"))
        for name in names.split():
            found[name] = Package(what, role)
    return found


PACKAGES = _table("""
fastapi | web | Turns Python functions into web addresses other programs can call
flask | web | A small web framework: maps addresses to Python functions
django | web | A full web framework with database models, admin pages and templates
rest_framework djangorestframework | web | Builds JSON APIs on top of Django
starlette | web | The low-level web toolkit underneath FastAPI
uvicorn gunicorn hypercorn | web | The server process that listens on a port and hands requests to the Python app
streamlit gradio | ui | Builds a web page straight from a Python script
express | web | The most common Node web framework: maps addresses to functions
koa @hapi/hapi fastify hono | web | A Node web framework: maps addresses to functions
@nestjs/common @nestjs/core | web | A structured Node framework built from modules, controllers and services
next | web | React framework that renders pages on the server and can also hold the API
nuxt | web | Vue framework that renders pages on the server
socket.io socket.io-client ws websockets | web | Keeps a two-way connection open, so the server can push messages at any time
requests httpx aiohttp urllib3 | web | Sends HTTP requests to other services
axios node-fetch got ky superagent | web | Sends HTTP requests to a server
graphql @apollo/client apollo-server strawberry graphene | web | Lets the caller ask for exactly the fields it needs through one address
grpcio grpc @grpc/grpc-js tonic | web | Fast calls between services with a strict, compiled contract
react | ui | Builds the screen from components that redraw when their data changes
react-dom | ui | Puts React components into the actual web page
react-native expo | ui | Builds phone apps with React
vue | ui | Builds the screen from components that react to data
svelte | ui | Compiles components into small, direct page updates
angular @angular/core | ui | A complete framework for large web interfaces
react-router react-router-dom | ui | Decides which screen to show for which address
redux @reduxjs/toolkit react-redux zustand jotai recoil mobx | ui | Keeps data shared between screens in one place
@tanstack/react-query react-query swr | ui | Fetches server data and keeps a fresh copy for the screen
tailwindcss | ui | Styles elements with small ready-made class names
bootstrap @mui/material antd @chakra-ui/react | ui | Ready-made buttons, forms and layout
lucide-react react-icons | ui | A set of icons
three d3 chart.js recharts echarts plotly | ui | Draws graphics or charts
framer-motion | ui | Animates elements on the page
vite webpack rollup parcel esbuild turbopack | tool | Bundles source files into what a browser can load
@vitejs/plugin-react | tool | Teaches Vite to compile React files
babel @babel/core typescript | tool | Compiles newer or typed code into plain JavaScript
eslint prettier ruff black flake8 pylint isort | tool | Checks or formats the code automatically
mypy pyright basedpyright | tool | Checks that values have the types the code says they have
postcss autoprefixer | tool | Processes CSS so that it works in more browsers
sqlalchemy | data | Works with SQL databases through Python classes
sqlmodel | data | SQLAlchemy models that double as Pydantic models
alembic | data | Changes the database layout step by step, with a history
psycopg2 psycopg asyncpg pg | data | Talks to a PostgreSQL database
pymysql mysqlclient mysql2 mysql | data | Talks to a MySQL database
sqlite3 aiosqlite better-sqlite3 rusqlite | data | Stores data in a single file, with no database server
pymongo motor mongodb mongoose | data | Talks to a MongoDB document database
redis ioredis aioredis | data | Talks to Redis, a very fast in-memory store used for caches and queues
prisma @prisma/client drizzle-orm typeorm sequelize knex | data | Works with the database through typed objects in place of raw SQL
boto3 botocore aws-sdk @aws-sdk/client-s3 | data | Talks to Amazon Web Services, such as S3 file storage
google.cloud firebase firebase-admin @supabase/supabase-js supabase | data | Talks to a hosted cloud backend
elasticsearch opensearchpy | data | Full-text search over many documents
qdrant_client pinecone chromadb faiss weaviate | data | Finds texts by meaning, by comparing vectors
celery rq dramatiq bullmq bull arq | data | Runs slow work in the background, outside the web request
kafka confluent_kafka kafkajs pika amqplib | data | Passes messages between services through a queue
airflow prefect dagster | tool | Runs data jobs on a schedule and in the right order
numpy | model | Fast maths on large arrays of numbers
pandas polars | model | Works with tables of data
scipy | model | Scientific maths: statistics, optimisation, signals
matplotlib seaborn | model | Draws charts
sklearn scikit-learn | model | Classic machine learning: regression, clustering, evaluation
xgboost lightgbm catboost | model | Strong models for table data, built from many decision trees
torch | model | Trains and runs neural networks, on GPU when there is one
tensorflow keras | model | Trains and runs neural networks
transformers | model | Downloads and runs pre-trained language and vision models
peft | model | Fine-tunes a large model by training only a small add-on
trl | model | Fine-tunes language models, including with human preference data
accelerate deepspeed bitsandbytes | model | Fits and speeds up large models across GPUs
datasets | model | Downloads and streams training data
tokenizers tiktoken sentencepiece | model | Cuts text into the pieces a model reads
vllm | model | Serves language models quickly to many users
openai | model | Calls OpenAI models, or any service with the same interface
anthropic @anthropic-ai/sdk | model | Calls Claude models
langchain langchain_core langgraph llama_index | model | Building blocks for applications around language models
mcp fastmcp @modelcontextprotocol/sdk | model | Offers tools to AI assistants over the Model Context Protocol
mlflow wandb | model | Records experiments: settings, results and models
cv2 opencv-python pillow PIL | model | Reads and changes images
pydantic zod joi yup | tool | Checks that incoming data has the right shape
pydantic_settings dotenv python-dotenv | tool | Reads settings from environment variables and .env files
pytest unittest | test | Runs the Python tests
jest vitest mocha chai @testing-library/react | test | Runs the JavaScript tests
playwright cypress selenium puppeteer | test | Drives a real browser, for tests or for scraping
hypothesis faker factory_boy | test | Makes up test data
loguru structlog winston pino | tool | Writes log messages
rich click typer argparse commander yargs prompt_toolkit | tool | Builds a command-line program
jinja2 handlebars ejs | web | Fills values into text or HTML templates
bs4 beautifulsoup4 scrapy lxml cheerio | tool | Reads data out of web pages
cryptography bcrypt passlib bcryptjs argon2 | tool | Encrypts data or stores passwords safely
jwt pyjwt jsonwebtoken jose python-jose | tool | Issues and checks signed login tokens
tree_sitter tree-sitter | tool | Reads source code into a syntax tree
yaml pyyaml js-yaml toml tomli | tool | Reads configuration files
sentry_sdk @sentry/node @sentry/react prometheus_client opentelemetry | tool | Reports errors, numbers or traces from the running program
stripe | web | Takes payments through Stripe
twilio sendgrid resend nodemailer | web | Sends messages or e-mail
lodash underscore ramda | tool | Small helper functions for lists and objects
dayjs moment date-fns luxon | tool | Works with dates and times
uuid nanoid | tool | Makes unique ids
gin github.com/gin-gonic/gin | web | A Go web framework: maps addresses to functions
github.com/gorilla/mux github.com/go-chi/chi github.com/labstack/echo github.com/gofiber/fiber | web | A Go router: maps addresses to functions
gorm.io/gorm | data | Works with SQL databases through Go structs
github.com/spf13/cobra | tool | Builds a Go command-line program
tokio | tool | Runs many waiting tasks at once in Rust
axum actix_web rocket warp | web | A Rust web framework: maps addresses to functions
serde serde_json | tool | Converts Rust values to and from JSON and other formats
diesel sqlx sea_orm | data | Talks to SQL databases from Rust
reqwest hyper | web | Sends HTTP requests from Rust
clap | tool | Builds a Rust command-line program
org.springframework | web | The Spring framework: web addresses, services and database access in Java
jakarta.persistence javax.persistence org.hibernate | data | Maps Java classes to database tables
org.junit junit | test | Runs the Java tests
kotlinx.coroutines | tool | Runs many waiting tasks at once in Kotlin
io.ktor | web | A Kotlin web framework
androidx android | ui | Building blocks of an Android app
shiny | ui | Builds a web page straight from R
ggplot2 | model | Draws charts in R from layers
dplyr tidyr tidyverse data.table | model | Works with tables of data in R
plumber | web | Turns R functions into web addresses
testthat | test | Runs the R tests
SwiftUI UIKit | ui | Builds the screens of an Apple app
""")

# Import name -> name in the package index, where they differ.
DISTRIBUTIONS = {
    "yaml": "pyyaml", "pil": "pillow", "cv2": "opencv-python", "sklearn": "scikit-learn", "bs4": "beautifulsoup4", "dotenv": "python-dotenv",
    "jwt": "pyjwt", "jose": "python-jose", "dateutil": "python-dateutil", "git": "gitpython", "psycopg2": "psycopg2-binary", "attr": "attrs",
    "magic": "python-magic", "docx": "python-docx", "pptx": "python-pptx", "serial": "pyserial", "usb": "pyusb", "crypto": "pycryptodome",
    "openssl": "pyopenssl", "rest_framework": "djangorestframework", "corsheaders": "django-cors-headers", "environ": "django-environ",
    "mysqldb": "mysqlclient", "websocket": "websocket-client", "skimage": "scikit-image", "faiss": "faiss-cpu", "fitz": "pymupdf",
    "telegram": "python-telegram-bot", "slugify": "python-slugify", "multipart": "python-multipart", "socketio": "python-socketio",
    "zmq": "pyzmq", "nacl": "pynacl", "ruamel": "ruamel.yaml", "umap": "umap-learn", "factory": "factory-boy", "llama_index": "llama-index",
}  # fmt: skip
# Installed along with another package, so importing them without declaring them works.
COMES_WITH = {
    "starlette": "fastapi", "pydantic": "fastapi sqlmodel openai anthropic langchain", "anyio": "httpx fastapi", "sqlalchemy": "sqlmodel alembic flask-sqlalchemy", "werkzeug": "flask", "jinja2": "flask", "click": "flask typer uvicorn",
    "numpy": "pandas scipy scikit-learn torch matplotlib xgboost", "botocore": "boto3", "torchgen": "torch", "_pytest": "pytest", "pluggy": "pytest", "urllib3": "requests",
    "certifi": "requests", "langchain_core": "langgraph", "pkg_resources": "setuptools", "mpl_toolkits": "matplotlib", "typing_extensions": "pydantic",
    "markupsafe": "jinja2", "h11": "httpx", "httpcore": "httpx", "pydantic_core": "pydantic", "huggingface_hub": "transformers", "scipy": "scikit-learn",
}  # fmt: skip


def describe(name: str) -> Optional[Package]:
    """The entry for an imported name: `sqlalchemy.orm`, `@scope/pkg/part` and `github.com/x/y/z` find their package."""
    tries = [name, name.lower()]
    for separator in ("/", ".", "::"):
        parts = name.split(separator)
        tries += [separator.join(parts[:n]) for n in range(len(parts) - 1, 0, -1)]
    return next((PACKAGES[t] for t in tries if t in PACKAGES), None)


# File names whose purpose is fixed by convention.
FILES = {
    "readme.md": "The front page of the project: what it is and how to start it.",
    "license": "The terms under which others may use this code.",
    "changelog.md": "What changed in each release.",
    "contributing.md": "How to contribute a change to this project.",
    "claude.md": "Standing instructions for Claude Code when it works in this project.",
    "agents.md": "Standing instructions for AI coding agents that work in this project.",
    "dockerfile": "The recipe that packs this program and everything it needs into one image that runs the same everywhere.",
    "docker-compose.yml": "Starts several containers together on one machine, for example the app and its database.",
    "docker-compose.yaml": "Starts several containers together on one machine, for example the app and its database.",
    "compose.yaml": "Starts several containers together on one machine, for example the app and its database.",
    "compose.yml": "Starts several containers together on one machine, for example the app and its database.",
    ".dockerignore": "Files that must not be copied into the Docker image.",
    ".gitignore": "Files Git must not keep, such as build output, installed packages and secrets.",
    ".env.example": "A template of the settings this program reads. Copy it to .env and fill in your own values.",
    "makefile": "Short names for the commands people run often, such as `make test`.",
    "procfile": "Tells a hosting service which command starts the app.",
    "package.json": "The JavaScript project card: its packages and the commands you can run with npm.",
    "package-lock.json": "The exact version of every installed npm package. Generated, never edited by hand.",
    "yarn.lock": "The exact version of every installed package. Generated, never edited by hand.",
    "pnpm-lock.yaml": "The exact version of every installed package. Generated, never edited by hand.",
    "tsconfig.json": "How strictly TypeScript checks this project and what it compiles to.",
    "vite.config.js": "How Vite builds the interface, and where it sends API calls during development.",
    "vite.config.ts": "How Vite builds the interface, and where it sends API calls during development.",
    "tailwind.config.js": "The colours, spacing and fonts of the interface.",
    "tailwind.config.cjs": "The colours, spacing and fonts of the interface.",
    "postcss.config.js": "The steps that turn the source CSS into the final CSS.",
    "postcss.config.cjs": "The steps that turn the source CSS into the final CSS.",
    "requirements.txt": "The Python packages this project needs. `pip install -r requirements.txt` installs them.",
    "pyproject.toml": "The Python project card: its name, packages and tool settings.",
    "setup.py": "Makes this Python project installable with pip. The older form of pyproject.toml.",
    "setup.cfg": "Settings for packaging and Python tools.",
    "poetry.lock": "The exact version of every installed package. Generated, never edited by hand.",
    "uv.lock": "The exact version of every installed package. Generated, never edited by hand.",
    "pytest.ini": "Settings for the Python tests.",
    "conftest.py": "Set-up that the Python tests in this folder share.",
    "go.mod": "The Go project card: its name and the packages it needs.",
    "go.sum": "Checksums that prove the downloaded Go packages were not altered. Generated.",
    "cargo.toml": "The Rust project card: its name and the packages it needs.",
    "cargo.lock": "The exact version of every Rust package. Generated.",
    "pom.xml": "The Java project card for Maven: its packages and how it is built.",
    "build.gradle": "How Gradle builds this project and which packages it needs.",
    "build.gradle.kts": "How Gradle builds this project and which packages it needs.",
    "gemfile": "The Ruby packages this project needs.",
    "composer.json": "The PHP packages this project needs.",
    "description": "The R package card: its name and the packages it needs.",
    "cmakelists.txt": "How CMake builds this C or C++ project.",
    "schema.prisma": "The database tables, described for Prisma.",
    "index.html": "The page the browser loads first. It pulls in the scripts and styles.",
    "nginx.conf": "How the nginx web server passes requests on to the app.",
    "chart.yaml": "The card of a Helm chart, a package of Kubernetes files.",
    "values.yaml": "The settings a Helm chart fills into its Kubernetes files.",
}  # fmt: skip
