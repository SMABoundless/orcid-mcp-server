# ORCID MCP Server

An MCP (Model Context Protocol) server that provides tools for searching the [ORCID](https://orcid.org) registry, reading researcher profiles, retrieving publications, and exporting citations in RIS and BibTeX formats.

Built with [FastMCP](https://github.com/modelcontextprotocol/python-sdk) and the ORCID Public API v3.0.

## Tools

| Tool | Description |
|------|-------------|
| `orcid_search` | Search for researchers by name, affiliation, keyword, DOI, or advanced Solr query |
| `orcid_read_record` | Read a researcher's full profile (bio, employment, education, keywords) |
| `orcid_read_works` | Get publications from a researcher's ORCID record |
| `orcid_export_ris` | Export retrieved works, with their authors, as RIS (for Zotero, EndNote, etc.) |
| `orcid_export_bibtex` | Export retrieved works, with their authors, as BibTeX |

## Setup

### 1. Install

```bash
cd orcid-mcp-server
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 2. Add to Claude Desktop

Add this to your `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "orcid-mcp": {
      "command": "/path/to/orcid-mcp-server/venv/bin/python",
      "args": ["/path/to/orcid-mcp-server/server.py"]
    }
  }
}
```

Or if using Claude Code CLI:

```bash
claude mcp add orcid-mcp \
  /path/to/orcid-mcp-server/venv/bin/python \
  /path/to/orcid-mcp-server/server.py
```

### 3. Optional: ORCID API credentials

The server works without credentials: ORCID's Public API allows 25,000 reads a day without them. Free public API credentials raise that to 100,000 a day. Register for them at [ORCID Developer Tools](https://info.orcid.org/documentation/integration-guide/registering-a-public-api-client/), then give both to the server as environment variables:

```json
"env": {
  "ORCID_CLIENT_ID": "your-client-id",
  "ORCID_CLIENT_SECRET": "your-client-secret"
}
```

With Claude Code CLI, add `-e ORCID_CLIENT_ID=your-client-id -e ORCID_CLIENT_SECRET=your-client-secret` to the command above.

Both are needed; one alone is not used. If ORCID does not accept them, the server logs a warning and carries on without credentials.

## Searching

| `search_type` | What it matches |
|------|-------------|
| `name` (default) | Every word must be in the researcher's name, in any order: "Laurel Haak" and "Haak, Laurel" find the same person. An ORCID iD finds that record. |
| `affiliation` | The organization name as a phrase, such as "Northwestern University" |
| `keyword` | A keyword researchers gave on their record, as a phrase |
| `doi` | Records that list the work with this DOI |
| `advanced` | A [Solr query](https://info.orcid.org/documentation/api-tutorials/api-tutorial-searching-the-orcid-registry/) sent as written, such as `family-name:Einstein AND keyword:Relativity` |

## Usage examples

Once connected, you can ask Claude things like:

- "Search ORCID for researchers at Northwestern University working on machine learning"
- "Look up the ORCID profile for 0000-0002-1825-0097"
- "Get the publications for this researcher and export them as RIS for Zotero"

## License

MIT

<!-- mcp-name: io.github.SMABoundless/orcid -->
