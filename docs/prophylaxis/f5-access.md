# F5 BIG-IP – merania a oprávnenia

Overenie 29. 12. 2026 na BIG-IP tenant TMOS 17.5.1.11, obmedzený účet v TMSH.
Zdrojom sú interaktívne odpovede zariadenia a export Atlasu z rovnakého dňa.
Výsledky platia pre tento účet a tento tenant. Atlas cez SSH používa samostatné kanály bez PTY.

| Meranie | Pozorovanie | Ďalšie overenie |
| --- | --- | --- |
| Uptime | V automate chýba údaj v `show sys performance system` aj `show sys clock`. Manuálne `show sys host-info` ukázalo CPU a pamäť. `show sys availability` vrátilo `Unexpected Error: Error: open`. | Požiadať správcu o podporovaný zdroj času od štartu tenantu. Dostupnosť služby a počet CPU tickov neposkytujú overený uptime. |
| Filesystémy | `show sys disk ?` ponúka application-volume a directory. `show sys disk` vrátilo `Can't find disk for VG vg-db-vda` a chyby mountov pre /config, /shared, /var a /var/log. | Nechať správcu porovnať s `df -h` priamo v tenante. Príčina chyby a skutočný stav mountov sú neoverené. |
| NTP | `list sys ntp` dáva konfiguráciu. `show sys service ntpd` vrátilo `You must be root to run this command.` | Správca môže overiť zvoleného peera a dosiahnuteľnosť cez `ntpq -np`, ak má tento nástroj dostupný. Samotný beh služby nedokazuje synchronizáciu. |
| Utility | `run util ?` neponúklo uptime, df ani ntpq. | Pre automatizáciu overiť samostatný zdroj iba na čítanie. Nemeniť rolu Atlasu na root. |
| LTM | Interaktívne overené udalosti member up/down, monitor Virtual Address, obnova poolu, chyby bez členov a Incremental sync complete. | V novom Full Collection skontrolovať Weekly Logs, počty vybraných notice a prípadný fallback. Vzor má navyše vetvu pre sync nezávislú od názvu skupiny. Formáty ďalších HA prechodov čakajú na vzorku. |

Zlyhávajúce sondy sú mimo automatického balíka. Z uvedených testov iba príkaz pre ntpd explicitne požaduje root. Pri ďalšom teste doplniť verziu, režim prístupu, príkaz a anonymizovanú chybu alebo hlavičku. Nevkladať cookies, heslá ani výpis konfigurácie.
