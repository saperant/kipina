# Glossary

Code uses English names. The UI is Finnish first. This table maps the scouting
domain terms (and the old Kipa identifiers) to the names used in Kipinä.

| Finnish (UI / old Kipa) | Code name | Meaning |
|---|---|---|
| Kisa | `Competition` | A competition |
| Sarja | `Series` | Series / class (age group etc.); results are calculated within one series |
| Vartio | `Patrol` | A team of scouts; the competing unit |
| Tehtävä | `Task` | A task (checkpoint/activity) scored for every patrol |
| Osatehtävä | `SubTask` | Part of a task, named `a`, `b`, `c`… |
| Syötemääritte | `InputDefinition` | One input field of a sub-task |
| Syöte | `Input` | One patrol's value for one input definition |
| Parametri | `Parameter` | Named constant substituted into a formula |
| Kaava | formula | Calculation rule of a sub-task |
| Tarkistus(syöte) | verification input | Second entry of the same value to catch typos |
| Tuomarineuvosto | jury override | Judges' council overriding a computed score |
| Keskeyttänyt | dropped out | Patrol stopped competing from task N onward |
| Ulkopuolella | outside the competition | Patrol scored but listed separately |
| Laskenta | `Ranking` | A separate ranking of some patrols, scored as if the others didn't exist (e.g. district championship) |
| Poiminta | `Selection` | Patrols picked from a ranking's results with their points and placements (e.g. rovers) |
| Rasti | checkpoint | Place where a task is done; judges work here |
| Tulospalvelu | results office | Where results are entered and checked |
| Omistaja / Järjestäjä / Tuomari / Katsoja | `Role.OWNER` / `ORGANISER` / `JUDGE` / `VIEWER` | Roles in a competition |
| Pääsykoodi | `AccessCode` | Code giving a judge access without an account |
| Kutsu | `Invitation` | Link for creating an account / joining a competition |
| Lyhenne | `slug` | Short name of a competition in URLs |

Only `Competition` exists in the code so far; the other models come with the
competition data model.
