# Local web search

Cado defaults to a local SearXNG search service, with anonymous public search adapters and an optional keyless Tavily fallback. No search API key is required for the default configuration. Search coverage and upstream availability vary.

## Start search

Install Docker Desktop or configure a supported local SearXNG endpoint. The native app can start its private local Compose service when you open it. In Settings → Integrations, check the service and run a test query. For source development from the repository root:

```sh
./search/start.sh
./search/health.sh
```

The source-development service defaults to port 8888; the standalone alpha defaults to port 8889 and a separate Compose project. Do not expose the local search service publicly. If Docker is unavailable, supported direct public fallback may remain available. Search settings control cache freshness, search budget and provider choice.

Cado records search and retrieval evidence, requires actual retrieved excerpts for cited comparisons, and distinguishes source-supported interpretations from uncertain and conflicting claims. Sources may be cached and subject to recency limitations. Review the reports before relying on them.
