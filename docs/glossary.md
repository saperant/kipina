# Glossary

Code uses English names. The UI is Finnish first. This table maps the scouting
domain terms (and the old Kipa identifiers) to the names used in Kipinä.

| Finnish (UI / old Kipa) | Code name | Meaning |
|---|---|---|
| Kisa | `Competition` | A competition |
| Sarja | `Series` | Series / class (age group etc.); results are calculated within one series |
| Vartio | `Patrol` | A team of scouts; the competing unit |
| Tehtävä | `Task` | A task (activity) scored for every patrol of a series |
| Osatehtävä | `SubTask` | Part of a task, named `a`, `b`, `c`… |
| Syötemääritte | `InputDefinition` | One input field of a sub-task |
| Syöte | `InputValue` | One patrol's value for one input definition |
| Parametri | `Parameter` | Named constant substituted into a formula |
| Kaava | formula | Calculation rule of a sub-task |
| Tarkistus(syöte) | verification input | Second entry of the same value to catch typos |
| Tietojen syöttö: kerran / kahteen kertaan (tarkistussyöttö) | `Competition.entry_mode` (`single` / `double`) | Whether a task is marked checked by hand or automatically when the two entries agree |
| Tarkistettu | `Task.verified` | Task whose results are shown (S otherwise) |
| Kisan määrittely | competition definition page (`settings` URL) | Basic information, data entry mode, tie-breaks and patrol lists |
| Tuomarineuvosto | `JuryOverride` | Judges' council overriding a computed score |
| Keskeyttänyt | dropped out | Patrol stopped competing from task N onward |
| Ulkopuolella | outside the competition | Patrol scored but listed separately |
| Ei saapunut | `Patrol.absent` (did not arrive) | Patrol kept but left out of entry and results as if it didn't exist |
| Laskenta | `Ranking` | A separate ranking of some patrols, scored as if the others didn't exist (e.g. district championship) |
| Poiminta | `Selection` | Patrols picked from a ranking's results with their points and placements (e.g. rovers) |
| Tehtäväpohja | `Checkpoint` (its template `Task`) | A task defined once for the competition; series tasks are copies of it (UI: "task template") |
| Rasti | `Checkpoint.number` | Place where tasks are done, optional; several task templates can share a number. The UI says *rasti* only for the place (and checkpoint judges), never for the task definition |
| Tulospalvelu | results office | Where results are entered and checked |
| Omistaja / Järjestäjä / Tuomari / Katsoja | `Role.OWNER` / `ORGANISER` / `JUDGE` / `VIEWER` | Roles in a competition |
| Pääsykoodi | `AccessCode` | Code giving a judge access without an account |
| Kutsu | `Invitation` | Link for creating an account / joining a competition |
| Lyhenne | `slug` | Short name of a competition in URLs |
| Lukumääräsarake | `InputDefinition.counted` | An input counting the sheet's items of one point value (count check) |
| Odotettu lukumäärä yhteensä | `SubTask.expected_count` | What the count columns must add up to for every patrol (e.g. 12 items on the sheet) |
| Testivartio | `TrialPatrol` | Made-up patrol for checking a series' formulas |
| Uudet säännöt | `scoring.rules.NEW` | Scoring profile that fixes old Kipa's quirks (R1–R8) |
