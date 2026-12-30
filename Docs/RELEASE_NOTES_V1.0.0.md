# Public distribution of the 1.0.0 engine

This is a fresh database distribution. Importing a private database is unsupported. The application uses generic archive and local relay identifiers. Human approval still requires a verified external receipt. No receipt, release approval or supplier evidence ships with the source.

The landscape provider adds GET and POST on the landscape collection, POST on a job action and GET on the image. See [the API guide](AGENT_API.md). Demo progress uses a separate SQLite file next to the main database. Schema 18 remains the engine schema. The public package changelog starts at 0.1.0.

The [limitations](KNOWN_LIMITATIONS.md) apply to all local runs. This distribution makes no production or GPU certification claim.
