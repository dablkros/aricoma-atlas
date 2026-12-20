# Cisco Nexus 9000 – cisco-nxos-base 1.0

## Výber a kompatibilita

**Fakt podľa zdrojov Atlasu vo verzii f810576.** [Platforma](../../atlas/prophylaxis/platforms.py) `cisco-nxos` už podporovala `cisco_raw`, `network_cli` cez SSH a `cisco.nxos.nxos`. Pôvodný plný výber mal 15 príkazov vrátane konfigurácie a neobmedzeného `show logging`. Existujúci [register](../../catalog/prophylaxis/cisco_commands.yaml) obsahuje aj staršie varianty pre historické výsledky. Spustiteľný zoznam pre `full_collection` určuje poradie ID v `raw_packs.cisco-nxos.commands`. Režim `identity` zachováva pôvodné dva príkazy a spracovanie identity. Pri oboch voľbách vyhráva plný zber.

**Manuálna validácia operátorom.** Na C93360YC-FX2 s NX-OS 10.4(5) bolo potvrdených 13 diagnostických príkazov a pôvodný výber posledných 1 000 záznamov. Dňa 20. 12. 2026 operátor potvrdil prijatie časového filtra na Nexuse a vrátený záznam zo 14. decembra. Úplnosť výstupu, ďalšie modely a živá cesta cez Atlas zostávajú neoverené.

| Poradie | Skupina | Príkazy |
| --- | --- | --- |
| 1–5 | Systém a hardvér | `show version`, `show inventory`, `show module`, `show environment`, `show system resources` |
| 6–8 | Rozhrania | `show interface brief`, `show interface counters errors`, `show port-channel summary` |
| 9–12 | L2, vPC a L3 | `show vlan brief`, `show spanning-tree`, `show vpc`, `show ip route` |
| 13 | Logy | `show logging logfile start-time <od> end-time <do>` |
| 14 | Čas | `show ntp peer-status` |

Všetky položky sú povinné a používajú `ansible_command_timeout`. [Rola Cisco](../../automation/roles/atlas_check/tasks/raw/cisco.yml) používa sekvenčný `ansible.netcommon.cli_command`, chránený lokálny súbor s právami 0600 a existujúci reset spojenia. Atlas v tomto režime nespúšťa parser ani nenačítava konfiguráciu. Príkazy navyše pre vPC, routing a ďalšie rozšírenia nie sú aktivované.

## Týždenné logy

Začiatok intervalu je presne 168 hodín pred začiatkom behu v UTC. Oba konce sa samostatne prevedú do pásma NetBox Site. Pri chýbajúcom, neplatnom alebo nejednoznačnom lokálnom čase sa dotaz preskočí a ostatné príkazy pokračujú. Holé `show logging logfile` je iba označenie preskočeného príkazu. Atlas nikdy neskúša posledných 1 000 záznamov ani neobmedzený výpis. Odmietnutá syntax, prázdny výstup, stránkovanie a skrátenie sú viditeľné v reporte.

[Cisco System Management Configuration Guide 10.4(x)](https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/104x/config-guides/cisco-nexus-9000-series-nx-os-system-management-configuration-guide-release-104x/m-configuring-system-message-logging-10x.html) uvádza hranice dotazu, maximálnu veľkosť súboru a rotáciu perzistentných logov. Počet dostupných dní závisí od nastavení aj objemu udalostí. Atlas zachováva odpoveď sprístupnenú cez CLI bez čítania rotovaných súborov. Aplikačný limit `ATLAS_PROPHYLAXIS_RAW_COMMAND_MAX_BYTES` je predvolene 1 MiB na príkaz, najviac 10 MiB. Uplatní sa po prijatí výstupu cez Ansible. Skrátený výstup má `truncated=true` a nepočíta sa medzi úspešné príkazy.

## Nasadenie a POC

1. Prenes schválenú revíziu na Atlas VM. Mimo aktívnych behov spusti `sudo atlasctl deploy` z inštalácie Atlasu. Backend a používané VPN kolektory musia mať rovnakú verziu.
2. V NetBoxe skontroluj platformu `cisco-nxos`, primárnu IP, tenanta, Site → Time zone a credential profile. Porovnaj čas s `show clock`. Over dôveryhodný SSH kľúč v používanom known_hosts a účet s právom iba na čítanie v OpenBao `devices/credentials/cisco/<profil>/prophylaxis`.
3. Pre schválený testovací Nexus nastav Profylaxia a Full collection. Pred spustením skontroluj všetky oprávnené zariadenia zvoleného tenanta. Výber zákazníka môže spustiť aj ďalšie zariadenia.
4. V Browse reports vyber lokalitu a zariadenie. Skontroluj 14 výsledkov, časové hranice a posledný príkaz NTP aj pri chybe logu. V JSON v1.0 očakávaj `platform=cisco-nxos`, `driver=nxos`, `collection_stats` a `collection_output`. V Weekly Logs stiahni manifest a `logging.log`. Pri výstupe sa bajty UTF-8 musia zhodovať s dekódovaným `raw_cli` po maskovaní tajomstiev.
5. Na VM sú súbory pod `logs/<netbox_device_id>/` v adresári behu. Spoločný index je `logs/manifest.json`. Pri chybe bez výstupu zostáva iba záznam manifestu. Na schválenom zariadení porovnaj identický príkaz z JSON s ručným výpisom vrátane konca výstupu. Samotná zhoda JSON a súboru nedokazuje úplnosť prenosu zo switcha.

## Lokálne testy

`PYTHONPATH=tests python3 -m unittest test_cisco_nxos test_cisco_raw test_cisco_registry test_f5_weekly`

Testy používajú syntetické výstupy a izolované reporty. Lokálna skúška cez Ansible Runner s náhradou modulu CLI overuje poradie, odovzdanie parametrov a zápis výsledku. Živé SSH, AAA, oprávnenia a správanie stránkovania treba overiť pri POC.
