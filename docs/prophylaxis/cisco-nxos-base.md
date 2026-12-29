# Cisco Nexus 9000 – cisco-nxos-base 1.1

## Výber a kompatibilita

**Fakt podľa zdrojov Atlasu vo verzii f810576.** [Platforma](../../atlas/prophylaxis/platforms.py) `cisco-nxos` už podporovala `cisco_raw`, `network_cli` cez SSH a `cisco.nxos.nxos`. Pôvodný plný výber mal 15 príkazov vrátane konfigurácie a neobmedzeného `show logging`. Existujúci [register](../../catalog/prophylaxis/cisco_commands.yaml) obsahuje aj staršie varianty pre historické výsledky. Spustiteľný zoznam pre `full_collection` určuje poradie ID v `raw_packs.cisco-nxos.commands`. Režim `identity` zachováva pôvodné dva príkazy a spracovanie identity. Pri oboch voľbách vyhráva plný zber.

**Manuálna validácia operátorom na C93360YC-FX2 s NX-OS 10.4(5).** K pôvodným 14 príkazom pribudlo 22. Z nich 12 dostalo pri manuálnom teste výsledok OK a 10 zobrazilo stránkovanie. Pri stránkovaných príkazoch je potvrdená syntax. Úplnosť prenosu cez Atlas treba overiť na zariadení. `show radius-server statistics` pri teste neprešiel. [Cisco 10.4(x), R Show Commands](https://www.cisco.com/c/en/us/td/docs/dcn/nx-os/nexus9000/104x/command-reference/show/b_n9k_show_commands_104x/m_r_showcmds.html) uvádza povinný parameter hostiteľa. Atlas adresu RADIUS servera neodvodzuje.

| Poradie | Skupina | Príkazy |
| --- | --- | --- |
| 1–5 | Systém a hardvér | `show version`, `show inventory`, `show module`, `show environment`, `show system resources` |
| 6–8 | Rozhrania | `show interface brief`, `show interface counters errors`, `show port-channel summary` |
| 9–12 | L2, vPC a L3 | `show vlan brief`, `show spanning-tree`, `show vpc`, `show ip route` |
| 13–14 | Čas a názov | `show clock`, `show hostname` |
| 15–18 | Rozhrania a optika | `show interface`, `show interface description`, `show interface status`, `show interface transceiver details` |
| 19–21 | IP a MAC | `show ip interface brief`, `show ip arp`, `show mac address-table` |
| 22–23 | Susedia | `show cdp neighbors detail`, `show lldp neighbors detail` |
| 24–25 | Procesy | `show processes cpu history`, `show processes memory` |
| 26–29 | Licencie a certifikáty | `show license summary`, `show license all`, `show license usage`, `show crypto ca certificates` |
| 30–32 | Úložisko a diagnostika | `show cores`, `dir bootflash:`, `show diagnostic result module all` |
| 33–34 | NTP | `show ntp status`, `show ntp peers` |
| 35 | Logy | `show logging logfile start-time <od> end-time <do> &#124; include ".*-[0-4]-&#124;%ETHPORT-5-IF_(UP&#124;DOWN_)&#124;%ETH_PORT_CHANNEL-5-(PORT_&#124;FOP_CHANGED)&#124;%VPC-5-"` |
| 36 | NTP | `show ntp peer-status` |

Všetky položky sú povinné a používajú `ansible_command_timeout`. [Rola Cisco](../../automation/roles/atlas_check/tasks/raw/cisco.yml) používa sekvenčný `ansible.netcommon.cli_command`, chránený lokálny súbor s právami 0600 a existujúci reset spojenia. Zber okrem filtrovania logov ukladá pôvodné výstupy a nenačítava konfiguráciu. Pri otvorení reportu Atlas použije existujúce šablóny pre `show version` a `show inventory`. Ak zariadenie neuvádza build, v prehľade sa zobrazí dostupný názov obrazu pod označením Boot image. Export JSON zostáva nezmenený.

## Úplné výpisy

Na začiatku SSH relácie pre NX-OS Full Collection rola odošle `terminal length 0` podľa [Cisco Troubleshooting Guide 10.4(x)](https://www.cisco.com/c/en/us/td/docs/dcn/nx-os/nexus9000/104x/troubleshooting/cisco-nexus-9000-series-nx-os-troubleshooting-guide-104x.pdf#page=111). Toto nastavenie relácie sa nepočíta ako diagnostický výsledok. Ak vo výstupe ostane výzva stránkovača, Atlas uvedie `interactive_pagination`. Pri čakaní na neukončený výpis môže nastať timeout.

Položky 15–18, 22–25, 27 a 32 sú v registri označené `paged_commands`. Každá má samostatný limit 10 MiB. Pri ostatných položkách platí pôvodný limit nastavený v Atlase. V Browse reports načíta tlačidlo Load raw CLI output pre NX-OS Full Collection celý uložený text. Ak zber prekročil limit, zostane upozornenie o skrátení. VPN klient pri tejto kolekcii počíta s 900 sekundami pre Runner a 30 sekundami pre prenos výsledku.

## Browse reports a TXT

Full Collection zachováva 36 príkazov a pôvodný JSON export. Výpočty využívajú aj staršie uložené výstupy.
TXT nového behu obsahuje súhrnné metriky. Detail CLI zostáva v pôvodných kategóriách.

- **System Health** ukazuje využitie CPU podľa idle, pamäť, bootflash, uptime, zdroj času, vybraného NTP peera (stratum a reach), ventilátory, napájanie, teploty, diagnostiku modulov a licencie.
- **vPC Health** vyhodnocuje peer, keepalive, konzistenciu, peer link a jednotlivé vPC. Bez úplných vstupov nepotvrdí stav OK.
- **Certificates** porovnáva notAfter s časom zberu v UTC. Hranice sú 30, 60 a 90 dní. Dôveryhodnosť reťazca sa nevyhodnocuje.
- **Port Stability** spája stav portu, príznaky členstva v port-channel a nenulové kumulatívne počítadlá. Aspoň dve správy ETHPORT IF_UP aj dve IF_DOWN pre ten istý port za sledované obdobie znamenajú možné kolísanie. Zmeny členstva sa počítajú osobitne. Ide o počty správ, z ktorých sa nedá určiť presný počet výpadkov. Staré reporty bez vybraných udalostí úrovne 5 nemajú spoľahlivú históriu prechodov.
- **Weekly Logs** zoskupuje uložené riadky podľa facility, úrovne a kódu. Prvý a posledný čas sú v poradí súboru. Do UI sa posiela najviac 100 skupín, 500 portov, 500 vPC a 500 certifikátov. Hodnoty cookie v nových logoch sa maskujú.

### Stav overenia na NX-OS 10.4(5)

Dňa 29. 12. 2026 používateľ v CLI overil rozšírený filter v okne 22.–29. 12. Výstup obsahoval tri chyby a dve varovania. V tomto okne sa nepotvrdilo zachytenie udalostí úrovne 5. Spracovanie prechodov bolo overené lokálne na staršom výpise z rovnakého Nexusu. Pri najbližšom zbere s existujúcimi zmenami portov porovnať Weekly Logs a Port Stability s CLI. Zariadenie pri teste nehlásilo chýbajúce oprávnenia. Nie je potrebné meniť stav portov ani rolu účtu.

## Týždenné logy

Nexus použije priamo na zariadení pevný filter `| include ".*-[0-4]-|%ETHPORT-5-IF_(UP|DOWN_)|%ETH_PORT_CHANNEL-5-(PORT_|FOP_CHANGED)|%VPC-5-"`.
Číslo môže byť aj v texte správy, preto Atlas ešte overí hlavičku.
Počty v reporte vychádzajú len z prijatých riadkov. Prázdny úspešný výstup
má stav `no_matches`. Pri odmietnutí filtra sa príkaz bez filtra neopakuje.

Pri novom plnom zbere Atlas po prijatí a maskovaní CLI uloží iba syslog udalosti
úrovní 0–4 (Emergency, Alert, Critical, Error, Warning). Rozhoduje hlavička
záznamu. Z úrovne 5 uchová aj ETHPORT IF_UP a IF_DOWN_*, ETH_PORT_CHANNEL PORT_UP, PORT_DOWN, PORT_SUSPENDED, FOP_CHANGED a VPC. Počet selected_notice je podmnožinou prijatej úrovne 5. Ostatné udalosti úrovní 5–7 a riadky bez rozpoznanej úrovne vrátane samostatných
pokračovaní správ sa zahodia pred uložením reportu. Filter nemení nastavenie
zariadenia ani staršie reporty. JSON, samostatný log a ZIP obsahujú rovnaký
filtrovaný výstup. Weekly Logs a manifest uvádzajú počty podľa úrovní pred
limitom reportu. `filtered_out` znamená, že príkaz vrátil len nižšie priority.
`unclassified` upozorňuje na nerozpoznané riadky pri prázdnom výsledku.
Skrátenie na strane zariadenia alebo prenosu môže ovplyvniť úplnosť.

Začiatok intervalu je presne 168 hodín pred začiatkom behu v UTC. Oba konce sa samostatne prevedú do pásma NetBox Site. Pri chýbajúcom, neplatnom alebo nejednoznačnom lokálnom čase sa dotaz preskočí a ostatné príkazy pokračujú. Holé `show logging logfile` je iba označenie preskočeného príkazu. Atlas nikdy neskúša posledných 1 000 záznamov ani neobmedzený výpis. Odmietnutá syntax, prázdny výstup, stránkovanie a skrátenie sú viditeľné v reporte.

[Cisco System Management Configuration Guide 10.4(x)](https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/104x/config-guides/cisco-nexus-9000-series-nx-os-system-management-configuration-guide-release-104x/m-configuring-system-message-logging-10x.html) uvádza hranice dotazu, maximálnu veľkosť súboru a rotáciu perzistentných logov. Počet dostupných dní závisí od nastavení aj objemu udalostí. Atlas filtruje odpoveď CLI bez čítania rotovaných súborov. Aplikačný limit `ATLAS_PROPHYLAXIS_RAW_COMMAND_MAX_BYTES` je predvolene 1 MiB na príkaz, najviac 10 MiB. Uplatní sa po prijatí výstupu cez Ansible. Skrátený výstup má `truncated=true` a nepočíta sa medzi úspešné príkazy.

## Nasadenie a POC

1. Prenes schválenú revíziu na Atlas VM. Mimo aktívnych behov spusti `sudo atlasctl deploy` z inštalácie Atlasu. Backend a používané VPN kolektory musia mať rovnakú verziu.
2. V NetBoxe skontroluj platformu `cisco-nxos`, primárnu IP, tenanta, Site → Time zone a credential profile. Porovnaj čas s `show clock`. Over dôveryhodný SSH kľúč v používanom known_hosts a účet s právom iba na čítanie v OpenBao `devices/credentials/cisco/<profil>/prophylaxis`.
3. Pre schválený testovací Nexus nastav Profylaxia a Full collection. Pred spustením skontroluj všetky oprávnené zariadenia zvoleného tenanta. Výber zákazníka môže spustiť aj ďalšie zariadenia.
4. V Browse reports vyber lokalitu a zariadenie. Skontroluj 36 výsledkov, časové hranice a posledný príkaz NTP aj pri chybe logu. V JSON v1.0 očakávaj `platform=cisco-nxos`, `driver=nxos`, `collection_stats` a `collection_output`. V Weekly Logs stiahni manifest a `logging.log`. Pri výstupe sa bajty UTF-8 musia zhodovať s dekódovaným `raw_cli` po maskovaní tajomstiev.
5. Na VM sú súbory pod `logs/<netbox_device_id>/` v adresári behu. Spoločný index je `logs/manifest.json`. Pri chybe bez výstupu zostáva iba záznam manifestu. Na schválenom zariadení porovnaj identický príkaz z JSON s ručným výpisom vrátane konca výstupu. Samotná zhoda JSON a súboru nedokazuje úplnosť prenosu zo switcha.

## Lokálne testy

`PYTHONPATH=tests python3 -m unittest test_cisco_nxos test_cisco_raw test_cisco_registry test_f5_weekly`

Testy používajú syntetické výstupy a izolované reporty. Lokálna skúška cez Ansible Runner s náhradou modulu CLI overuje poradie, odovzdanie parametrov a zápis výsledku. Živé SSH, AAA, oprávnenia a správanie stránkovania treba overiť pri POC.

## Porovnanie 49 požadovaných príkazov

Stav [registra Cisco](../../catalog/prophylaxis/cisco_commands.yaml) s balíkom `cisco-nxos-base` 1.1 pre režim `full_collection`. Stĺpec Platformy uvádza presné zhody v aktívnych balíkoch. Pomlčka znamená, že daný zápis v aktívnych balíkoch chýba. Neurčuje podporu na konkrétnom zariadení. Príbuzný príkaz môže mať odlišný rozsah výstupu. Samotná prítomnosť šablóny v registri nedokazuje overenie na zariadení.

| Požiadavka | Platformy | NX-OS |
| --- | --- | --- |
| `dir` | IOS XE | Výpis `dir bootflash:` |
| `more flash:logfile.txt` | — | Mimo balíka |
| `show aaa-server protocol radius` | — | Vynechaný po teste RADIUS |
| `show arp` | IOS, IOS XE | Používa sa `show ip arp` |
| `show asp drop` | ASA | Mimo balíka |
| `show cdp neighbors` | — | Používa sa `show cdp neighbors detail` |
| `show clock` | NX-OS | Aktívny |
| `show crypto ca certificates` | NX-OS | Aktívny |
| `show env all` | — | Aktívny príbuzný `show environment` |
| `show environment` | IOS, IOS XE, NX-OS | Aktívny |
| `show failover history` | ASA | Mimo balíka |
| `show failover state` | — | Mimo balíka |
| `show flash: \| include crash` | — | Používa sa `show cores` a `dir bootflash:` |
| `show hardware` | — | Hardvér pokrýva inventár a moduly |
| `show hostname` | NX-OS | Aktívny |
| `show int desccription` | — | Používa sa `show interface description` |
| `show int status` | — | Používa sa `show interface status` |
| `show interface` | NX-OS | Aktívny |
| `show interfaces counters errors` | IOS, IOS XE | Aktívny príbuzný `show interface counters errors` |
| `show interfaces status` | IOS, IOS XE, C1200, C1300, CBS, CBS250/350 | Používa sa `show interface status` |
| `show interfaces transceiver` | IOS, IOS XE | Používa sa `show interface transceiver details` |
| `show inventory` | IOS, IOS XE, ASA, NX-OS, C1200, C1300, CBS, CBS250/350 | Aktívny |
| `show ip arp` | NX-OS | Aktívny |
| `show ip int brief` | — | Používa sa `show ip interface brief` |
| `show ip route` | IOS, IOS XE, NX-OS | Aktívny |
| `show license all` | IOS XE, NX-OS | Aktívny |
| `show license summary` | IOS XE, NX-OS | Aktívny |
| `show lldp neighbors` | — | Používa sa `show lldp neighbors detail` |
| `show logging` | IOS, IOS XE, ASA | Používa sa časový interval 168 h |
| `show logging last 1000` | — | Používa sa časový interval 168 h |
| `show logging last 2000` | — | Používa sa časový interval 168 h |
| `show mac address-table` | IOS XE, NX-OS | Aktívny |
| `show memory` | — | Používa sa `show processes memory` a `show system resources` |
| `show ntp associations` | IOS, IOS XE | Používa sa `show ntp peers` |
| `show ntp peer-status` | NX-OS | Aktívny |
| `show ntp status` | IOS XE, NX-OS | Aktívny |
| `show platform software status control-processor brief` | — | Využitie zdrojov cez `show system resources` |
| `show post` | — | Výsledky testov cez `show diagnostic result module all` |
| `show power inline` | IOS XE | Mimo balíka |
| `show processes cpu history` | NX-OS | Aktívny |
| `show route` | ASA | Používa sa `show ip route` |
| `show running-config` | IOS, IOS XE, ASA, C1200, C1300, CBS, CBS250/350 | Konfigurácia je mimo rozsahu |
| `show stack` | — | Mimo balíka |
| `show switch` | — | Mimo balíka |
| `show switch stack-ports summary` | — | Mimo balíka |
| `show system resources` | NX-OS | Aktívny |
| `show version` | IOS, IOS XE, ASA, NX-OS, C1200, C1300, CBS, CBS250/350 | Aktívny |
| `show vlan` | — | Aktívny príbuzný `show vlan brief` |
| `show vpc` | NX-OS | Aktívny |
