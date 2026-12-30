# When the AI model fails

**Found by** the first run with real keys, on December 30, 2026. The OpenAI key had expired. The run still finished: it took two news sites for companies to sell to, credited one with another company's product launch, and said only "Model unavailable".

**Decided**

1. With a model set up, discovery never guesses companies from the hosts of search results. If the model fails, or finds no company, the stage fails and says why. Nobody pays for research on the wrong companies. Without a model, the old guess stays: it is all that setup has, and each result says to verify the company.
2. A refused key (401 or 403) is named as such, for models and search alike.
3. Three refused or failed calls in a row to one provider alert the operator, once a day while it lasts, with the reason. A working call clears it. The count starts again with the server.
4. `python -m signalops.check` asks the provider whether the key and the model work. That request is free.

Later stages still fall back to rules and templates, as documented, because those only use the pages that were read.
