# Example RAG eval dataset

A tiny dataset to run the RAG eval without data of your own, and to test it. Each eval that needs new questions or fields adds them here.

The documents are trimmed pages of [Service-Public.fr](https://www.service-public.gouv.fr) (DILA), under [Licence Ouverte 2.0](https://www.etalab.gouv.fr/licence-ouverte-open-licence/):

- `photo-identite-guichet.md`: [F1357](https://www.service-public.gouv.fr/particuliers/vosdroits/F1357)
- `permis-changement-adresse.md`: [F250](https://www.service-public.gouv.fr/particuliers/vosdroits/F250)
- `casier-judiciaire-bulletin-3.md`: [F1420](https://www.service-public.gouv.fr/particuliers/vosdroits/F1420)

Taken from the 2026-11-14 snapshot of the [AgentPublic/service-public](https://huggingface.co/datasets/AgentPublic/service-public) dataset, trimmed and reformatted.
