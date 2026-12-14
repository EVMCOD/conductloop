"""The curated catalogue of MCP servers (task #249).

Twenty servers that people actually install, each with the command that
starts it, the variables it needs and the page that explains it. The list
is written here, in the code, because it is a product decision (what a
person finds in one click) and not something the machine learns at
runtime.

Nothing in this module runs a server. The catalogue is data: the page of
the connectors shows it, the person copies the JSON of one server and
pastes it into their MCP client, or fills the form of the app with it and
presses save. The secrets are not here either: what needs a key says
*which* key, and the key itself is typed by the person (it goes to the
keychain of the system, never to a file and never to a document).

Two languages, because the page is bilingual: every server says what it is
for in English and in Spanish. The page shows the Spanish line when the
app is in Spanish.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

# The sections of the catalogue. The page draws a title for each one, in
# the language of the app (see the mcp_category_* words of the page).
CATEGORIES = ("database", "search", "browser", "devtools", "productivity", "saas")


@dataclass(frozen=True)
class McpServer:
    """One server of the catalogue.

    ``command``/``args`` are the template that starts it (a program and its
    arguments, no shell). ``url`` is the address of the hosted servers:
    those are reached over HTTP, and the command is the bridge for the
    clients that only speak stdio. ``env`` holds the variables that are
    not secrets; ``secret_env`` holds the ones that are (the key of the
    provider), with a placeholder instead of the value.
    """

    id: str
    name: str
    category: str
    description_en: str
    description_es: str
    command: str
    args: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    secret_env: tuple[tuple[str, str], ...] = ()
    url: str = ""
    docs_url: str = ""
    transport: str = "stdio"

    def config(self) -> dict:
        """The entry of the mcpServers object, the way a client reads it."""
        if self.transport == "http" and self.url:
            return dict(url=self.url)
        out: dict = dict()
        out["command"] = self.command
        out["args"] = list(self.args)
        env = dict(self.env) | dict(self.secret_env)
        if env:
            out["env"] = env
        return out

    def public(self) -> dict:
        """What the API answers with. Everything here is data of the page."""
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "description": self.description_en,
            "description_en": self.description_en,
            "description_es": self.description_es,
            "transport": self.transport,
            "command": self.command,
            "args": list(self.args),
            "env": dict(self.env),
            "secret_env": dict(self.secret_env),
            "url": self.url,
            "docs_url": self.docs_url,
            "config": self.config(),
            "mcp_json": mcp_json(self),
        }


def mcp_json(server: McpServer) -> str:
    """The JSON of one server, ready to be pasted into a client."""
    servers = {server.id: server.config()}
    return json.dumps(dict(mcpServers=servers), indent=2, ensure_ascii=False)


# ── the catalogue ───────────────────────────────────────────────────────────

SERVERS: tuple[McpServer, ...] = (
    McpServer(
        id="postgres",
        name="PostgreSQL",
        category="database",
        description_en="Query a PostgreSQL database: schemas, tables and read-only SQL.",
        description_es="Consulta una base de datos PostgreSQL: esquemas, tablas y SQL de solo lectura.",
        command="npx",
        args=("-y", "@modelcontextprotocol/server-postgres",
              "postgresql://USER:PASSWORD@localhost:5432/DBNAME"),
        docs_url="https://github.com/modelcontextprotocol/servers-archived/tree/main/src/postgres",
    ),
    McpServer(
        id="sqlite",
        name="SQLite",
        category="database",
        description_en="Read and query a local SQLite database file.",
        description_es="Lee y consulta un fichero de base de datos SQLite local.",
        command="npx",
        args=("-y", "@modelcontextprotocol/server-sqlite", "--db-path", "/absolute/path/to/database.db"),
        docs_url="https://github.com/modelcontextprotocol/servers-archived/tree/main/src/sqlite",
    ),
    McpServer(
        id="supabase",
        name="Supabase",
        category="database",
        description_en="The hosted Supabase stack: projects, tables and the SQL editor.",
        description_es="La pila de Supabase alojada: proyectos, tablas y el editor SQL.",
        command="npx",
        args=("-y", "mcp-remote", "https://mcp.supabase.com/mcp"),
        url="https://mcp.supabase.com/mcp",
        transport="http",
        docs_url="https://supabase.com/docs/guides/getting-started/mcp",
    ),
    McpServer(
        id="brave-search",
        name="Brave Search",
        category="search",
        description_en="Search the web with Brave Search: results, news and images.",
        description_es="Busca en la web con Brave Search: resultados, noticias e imágenes.",
        command="npx",
        args=("-y", "@modelcontextprotocol/server-brave-search"),
        secret_env=(("BRAVE_API_KEY", "<your Brave Search API key>"),),
        docs_url="https://github.com/modelcontextprotocol/servers-archived/tree/main/src/brave-search",
    ),
    McpServer(
        id="exa",
        name="Exa",
        category="search",
        description_en="Neural web search: find pages, code and company information.",
        description_es="Búsqueda web neuronal: encuentra páginas, código e información de empresas.",
        command="npx",
        args=("-y", "exa-mcp-server"),
        secret_env=(("EXA_API_KEY", "<your Exa API key>"),),
        docs_url="https://github.com/exa-labs/exa-mcp-server",
    ),
    McpServer(
        id="fetch",
        name="Fetch",
        category="search",
        description_en="Fetch a URL and turn the page into clean markdown.",
        description_es="Descarga una URL y convierte la página en markdown limpio.",
        command="uvx",
        args=("mcp-server-fetch",),
        docs_url="https://github.com/modelcontextprotocol/servers-archived/tree/main/src/fetch",
    ),
    McpServer(
        id="playwright",
        name="Playwright",
        category="browser",
        description_en="Drive a real browser: open pages, click, fill forms, take screenshots.",
        description_es="Maneja un navegador real: abre páginas, haz clic, rellena formularios, haz capturas.",
        command="npx",
        args=("-y", "@playwright/mcp@latest"),
        docs_url="https://github.com/microsoft/playwright-mcp",
    ),
    McpServer(
        id="puppeteer",
        name="Puppeteer",
        category="browser",
        description_en="Drive Chrome with Puppeteer: navigate, click and screenshot.",
        description_es="Maneja Chrome con Puppeteer: navega, haz clic y haz capturas.",
        command="npx",
        args=("-y", "@modelcontextprotocol/server-puppeteer"),
        docs_url="https://github.com/modelcontextprotocol/servers-archived/tree/main/src/puppeteer",
    ),
    McpServer(
        id="filesystem",
        name="Filesystem",
        category="productivity",
        description_en="Read and write files in the folders you allow, one folder per server.",
        description_es="Lee y escribe ficheros en las carpetas que permitas, una carpeta por servidor.",
        command="npx",
        args=("-y", "@modelcontextprotocol/server-filesystem", "/path/to/allowed/folder"),
        docs_url="https://github.com/modelcontextprotocol/servers-archived/tree/main/src/filesystem",
    ),
    McpServer(
        id="memory",
        name="Memory",
        category="devtools",
        description_en="A knowledge graph the agent can write to and read from between sessions.",
        description_es="Un grafo de conocimiento que el agente puede escribir y leer entre sesiones.",
        command="npx",
        args=("-y", "@modelcontextprotocol/server-memory"),
        docs_url="https://github.com/modelcontextprotocol/servers-archived/tree/main/src/memory",
    ),
    McpServer(
        id="sequential-thinking",
        name="Sequential Thinking",
        category="devtools",
        description_en="A tool that thinks in steps: it reviews a problem one step at a time.",
        description_es="Una herramienta que piensa por pasos: repasa un problema paso a paso.",
        command="npx",
        args=("-y", "@modelcontextprotocol/server-sequential-thinking"),
        docs_url="https://github.com/modelcontextprotocol/servers-archived/tree/main/src/sequential-thinking",
    ),
    McpServer(
        id="github",
        name="GitHub",
        category="devtools",
        description_en="Repositories, issues, pull requests and code search of GitHub.",
        description_es="Repositorios, incidencias, pull requests y búsqueda de código de GitHub.",
        command="docker",
        args=("run", "-i", "--rm", "-e", "GITHUB_PERSONAL_ACCESS_TOKEN",
              "ghcr.io/github/github-mcp-server"),
        secret_env=(("GITHUB_PERSONAL_ACCESS_TOKEN", "<your GitHub personal access token>"),),
        docs_url="https://github.com/github/github-mcp-server",
    ),
    McpServer(
        id="sentry",
        name="Sentry",
        category="devtools",
        description_en="The errors of your projects: issues, stack traces and releases.",
        description_es="Los errores de tus proyectos: incidencias, trazas y versiones.",
        command="npx",
        args=("-y", "mcp-remote", "https://mcp.sentry.dev/mcp"),
        url="https://mcp.sentry.dev/mcp",
        transport="http",
        docs_url="https://docs.sentry.io/product/sentry-mcp/",
    ),
    McpServer(
        id="notion",
        name="Notion",
        category="productivity",
        description_en="Pages and databases of Notion: read, search and write notes.",
        description_es="Páginas y bases de datos de Notion: lee, busca y escribe notas.",
        command="npx",
        args=("-y", "mcp-remote", "https://mcp.notion.com/mcp"),
        url="https://mcp.notion.com/mcp",
        transport="http",
        docs_url="https://developers.notion.com/docs/mcp",
    ),
    McpServer(
        id="linear",
        name="Linear",
        category="productivity",
        description_en="Issues, projects and cycles of Linear, the tracker of the team.",
        description_es="Incidencias, proyectos y ciclos de Linear, el gestor del equipo.",
        command="npx",
        args=("-y", "mcp-remote", "https://mcp.linear.app/sse"),
        url="https://mcp.linear.app/sse",
        transport="http",
        docs_url="https://linear.app/docs/mcp",
    ),
    McpServer(
        id="slack",
        name="Slack",
        category="productivity",
        description_en="Channels, messages and users of a Slack workspace.",
        description_es="Canales, mensajes y usuarios de un espacio de trabajo de Slack.",
        command="npx",
        args=("-y", "@modelcontextprotocol/server-slack"),
        secret_env=(("SLACK_BOT_TOKEN", "<your Slack bot token>"),
                    ("SLACK_TEAM_ID", "<your Slack workspace id>")),
        docs_url="https://github.com/modelcontextprotocol/servers-archived/tree/main/src/slack",
    ),
    McpServer(
        id="cloudflare",
        name="Cloudflare",
        category="saas",
        description_en="Workers, DNS, logs and the edge of your own Cloudflare account.",
        description_es="Workers, DNS, registros y el borde de tu propia cuenta de Cloudflare.",
        command="npx",
        args=("-y", "mcp-remote", "https://mcp.cloudflare.com/mcp"),
        url="https://mcp.cloudflare.com/mcp",
        transport="http",
        docs_url="https://developers.cloudflare.com/agents/model-context-protocol/",
    ),
    McpServer(
        id="stripe",
        name="Stripe",
        category="saas",
        description_en="Payments, customers and subscriptions of your Stripe account.",
        description_es="Pagos, clientes y suscripciones de tu cuenta de Stripe.",
        command="npx",
        args=("-y", "mcp-remote", "https://mcp.stripe.com"),
        url="https://mcp.stripe.com",
        transport="http",
        docs_url="https://docs.stripe.com/mcp",
    ),
    McpServer(
        id="figma",
        name="Figma",
        category="saas",
        description_en="Design files of Figma: frames, components and the variables of a design.",
        description_es="Ficheros de diseño de Figma: marcos, componentes y variables de un diseño.",
        command="npx",
        args=("-y", "mcp-remote", "https://mcp.figma.com/mcp"),
        url="https://mcp.figma.com/mcp",
        transport="http",
        docs_url="https://developers.figma.com/docs/figma-mcp-server/",
    ),
    McpServer(
        id="zapier",
        name="Zapier",
        category="saas",
        description_en="Automations of Zapier: run the steps of a zap from the agent.",
        description_es="Automatizaciones de Zapier: ejecuta los pasos de un zap desde el agente.",
        command="npx",
        args=("-y", "mcp-remote", "https://mcp.zapier.com/api/mcp"),
        url="https://mcp.zapier.com/api/mcp",
        transport="http",
        docs_url="https://zapier.com/mcp",
    ),
)


def entries() -> list[dict]:
    """The catalogue, as the API answers with it."""
    return [s.public() for s in SERVERS]


def by_id(server_id: str) -> McpServer | None:
    """One server of the catalogue, or nothing."""
    for server in SERVERS:
        if server.id == server_id:
            return server
    return None


def categories_used() -> list[str]:
    """The sections that really have servers, in the order of the catalogue."""
    seen: list[str] = []
    for server in SERVERS:
        if server.category not in seen:
            seen.append(server.category)
    return [c for c in CATEGORIES if c in seen]

