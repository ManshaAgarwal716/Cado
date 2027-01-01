# Uninstall Cado Alpha

1. Stop active work, then quit Cado using its menu. Review any uncertain external actions before repeating them.
2. Move only the alpha app (`Cado.app` from the alpha release directory or Applications) to Trash. Your saved data remains in `~/Library/Application Support/Cado Alpha` and any exports or project edits remain in their original locations.
3. If you intend to delete **all alpha data**, back up the reports you want and review the directory in Finder before moving `~/Library/Application Support/Cado Alpha` to Trash. This removes the alpha database, memory, local credential file, task histories, workspace, optional browser runtime and logs. Leave the developer application's data alone. Emptying Trash permanently deletes it. Remove exported copies and backups only when you choose to do so.
4. If Cado started the alpha's SearXNG container and you no longer need it, stop the `cado-alpha-search` Compose project before removing its configuration. In the alpha data directory's `search` folder, run `docker compose -p cado-alpha-search stop`. Set `CADO_SEARCH_PORT=8889` if necessary. This leaves its volume/cache intact. Remove alpha-only Docker containers/volumes through Docker Desktop after reviewing the names and confirming that no other project uses them. Do not remove all Docker data.
5. Remove Cado Alpha from optional macOS Accessibility, Microphone, Speech Recognition and Notifications permission lists if you want. Revoke the provider key in the provider's console if it was dedicated to this app.

These instructions distinguish the alpha application from the personal developer version. Uninstalling does not undo project edits, external actions, provider-side records or data saved elsewhere.
