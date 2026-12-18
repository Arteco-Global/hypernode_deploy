# Storage Guard – funzionamento e gestione (AST-7315)

Storage Guard impedisce a recording e snapshot di avviarsi su un filesystem diverso da quello scelto durante l'installazione. Se il disco dati manca al boot, la directory usata come punto di mount può esistere anche sulla root. Scrivendo in quella directory si rischia di riempire il disco di sistema. Quando il disco dati viene montato, i file sulla root restano nascosti e continuano a occupare spazio.

La guard blocca solo le istanze interessate e riprova automaticamente. Docker e gli altri servizi possono avviarsi indipendentemente dalla disponibilità dei dischi secondari.

## 1. Servizi e piattaforme

La protezione riguarda i servizi per cui l'installer mostra i selettori del volume e dello spazio da riservare. Oggi sono **recording e snapshot**, sia nella suite principale sia nelle istanze aggiuntive. Database, message broker e altri servizi con volumi Docker restano esclusi.

La guard viene installata sul server Linux tramite gli script nativi, anche quando il launcher gira su un altro sistema operativo. Le installazioni locali Windows e macOS usano Docker Compose direttamente.

## 2. Cosa viene aggiunto alla macchina Linux

La guard gira sull'host con Python e systemd. Non richiede un container aggiuntivo. Viene aggiornata l'immagine di agent-k.

### File persistenti

Tutti i percorsi della tabella sono relativi a `/etc/.hypernode/storage-guard/`.

| File o directory | Funzione |
|---|---|
| `bootstrap.sh` | Installa o aggiorna i componenti della guard durante le procedure esplicite. |
| `guard.py` | Verifica i filesystem, supervisiona le istanze e gestisce i comandi locali. |
| `downloads/` | Conserva le risorse scaricate per poterle riutilizzare se il download non è disponibile. |
| `graphs/` | Contiene i manifest delle dipendenze per agent-k, privi di variabili applicative e comandi di healthcheck. |
| `instances/` | Registra per ogni istanza il percorso originale, l'UUID atteso, il progetto e lo stato di abilitazione o sospensione. |
| `projects/` | Conserva i Compose risolti e protetti, con le impostazioni e le immagini da usare al riavvio. |

I Compose risolti possono contenere credenziali. I file sensibili hanno permessi `0600`. Agent-k riceve in sola lettura i grafi delle dipendenze.

### Unità systemd e file temporanei

In `/etc/systemd/system/` vengono installate due definizioni.

- `hypernode-storage@.service` crea un supervisore indipendente per ogni istanza, ad esempio `hypernode-storage@recording.service` e `hypernode-storage@snapshot.service`. Per nomi complessi si usa la codifica di `systemd-escape`.
- `hypernode-storage-api.service` espone l'interfaccia di controllo locale usata da agent-k e dai comandi amministrativi.

In `/run/hypernode-storage/` vengono ricreati i bind mount privati, i lock delle istanze e il socket `control.sock`, accessibile a root.

## 3. Installazione e aggiornamento

| Operazione | Script sull'host, nella cartella `hypernode_deploy` |
|---|---|
| Nuova installazione Linux | `installer.sh` |
| Aggiornamento della suite | `native_update.sh` |
| Aggiornamento di un servizio aggiuntivo | `native_service_update.sh` |

Per migrare un server con istanze aggiuntive occorre aggiornare anche quelle. Se il launcher non rileva un'istanza ferma, l'updater aggiuntivo accetta il relativo file env tramite `--env-file`.

Durante la procedura gli script eseguono questi passaggi.

1. Recuperano i componenti della guard e preparano le unità systemd.
2. Leggono i file env esistenti e risolvono il Compose del progetto.
3. Fermano il vecchio agent-k per evitare interferenze. Sospendono le istanze da migrare, disattivano il riavvio automatico Docker e fermano i vecchi container interessati.
4. Determinano il filesystem atteso per ogni istanza e salvano registro, Compose protetto e grafo delle dipendenze.
5. Preparano le immagini e avviano i servizi ordinari.
6. Attivano i supervisori, distribuiscono agent-k compatibile e attendono l'avvio delle istanze abilitate.

Un aggiornamento interrotto può lasciare un'istanza sospesa. Per completare la migrazione si riesegue l'aggiornamento. Le immagini applicative di recording e snapshot possono restare alla versione `legacy`.

## 4. Requisiti e identificazione del volume

Sul server servono privilegi amministrativi, Linux con systemd, Python 3, util-linux (tra cui `findmnt`, `findfs`, `blkid` e `mount`), Docker e Compose v2 con supporto per configurazione JSON, profili e `bind.create_host_path`.

Prima di distribuire gli script occorre pubblicare un'immagine agent-k compatibile con etichetta `com.arteco.storage-guard-client=1`. Gli script e i componenti della guard devono essere disponibili sullo stesso ramo di deploy.

La migrazione legge `RECORDING_PATH` e `SNAPSHOT_PATH` dai file env esistenti, ad esempio `/etc/.hypernode/.hypernode-install-env.log` e `/etc/.hypernode/.hypernode-install-<istanza>-env.log`. I percorsi continuano a indicare le directory originali scelte dall'utente.

### Disco dati configurato in fstab

Con questi percorsi di esempio la guard cerca in `/etc/fstab` il mount più specifico per ciascun servizio.

```dotenv
RECORDING_PATH=/media/arteco/Data/recording
SNAPSHOT_PATH=/media/arteco/T/snapshot
```

Se `/media/arteco/Data` e `/media/arteco/T` sono configurati tramite UUID, la guard ricava automaticamente le due identità. Risolve anche i bind mount intermedi. Un mount specifico configurato ha precedenza sulla root anche quando il disco è assente.

### Disco di sistema scelto intenzionalmente

La guard riconosce automaticamente la root solo se tutte le verifiche concordano.

- Il percorso standard è `/recording` o `/snapshot`.
- Il file `.hypebundle` contiene il nome corretto dell'istanza, un GUID valido e la stessa identità macchina indicata da `MACHINE`.
- L'UUID della root in `fstab` coincide con quello del filesystem montato.
- Nessun mount più specifico è configurato per quel percorso.

Il servizio applicativo scrive `.hypebundle`. La guard lo legge come conferma dell'installazione esistente. Un marker sotto `/data1/recording` non autorizza mai da solo l'uso della root.

### Identità ambigua o non determinabile

La guard blocca l'istanza interessata. Dopo aver verificato il volume previsto, il supporto può indicare nel relativo file env solo la variabile necessaria e ripetere l'aggiornamento.

```dotenv
RECORDING_FILESYSTEM_UUID=<uuid-del-filesystem>
SNAPSHOT_FILESYSTEM_UUID=<uuid-del-filesystem>
```

Confrontare il risultato di `findmnt -T <percorso> -o TARGET,SOURCE,FSTYPE,UUID` con la configurazione persistente. Se il disco manca, il comando potrebbe mostrare la root. Non copiarne automaticamente l'UUID.

L'identità registrata viene conservata. La sostituzione del disco richiede una modifica intenzionale del registro a istanza ferma, descritta nella [procedura di migrazione](MIGRAZIONE_STORAGE_SUPPORTO.md).

## 5. Come cambia il Compose

Il modello del repository resta utilizzabile per le installazioni locali. Su Linux `guard.py prepare` produce la configurazione protetta che gli script usano per avviare la suite.

| Proprietà | Modello comune | Configurazione Linux protetta |
|---|---|---|
| `restart` | `unless-stopped` | `"no"` |
| Profilo dei recorder | Nessuno | `protected-storage` |
| Etichetta `com.arteco.storage-guard` | Assente | `true` |
| Sorgente del volume | Percorso scelto | Bind privato verificato |
| Creazione automatica della sorgente da Docker | Abilitata | Disabilitata |
| Immagine media | Tag configurato | ID dell'immagine installata, fissato all'attivazione |

Il profilo esclude i servizi protetti dal normale `compose up`. La politica di restart impedisce a Docker di riavviarli autonomamente. Sul server protetto usare la guard per le operazioni manuali. Avviare direttamente il modello originale aggirerebbe i controlli.

## 6. Avvio, supervisione e tempi di attesa

A ogni boot Docker avvia i servizi ordinari. Per ciascuna istanza abilitata il supervisore legge la configurazione locale e, se il container è fermo, richiama la procedura di avvio.

1. Verifica che l'istanza non sia sospesa e che abbia un UUID registrato.
2. Confronta l'UUID del percorso originale con quello atteso.
3. Verifica le dipendenze Compose, inclusi gli eventuali requisiti di stato `healthy`.
4. Prepara il bind privato e verifica di nuovo l'UUID sul bind.
5. Ricrea il container dal Compose locale con `--no-deps --force-recreate --pull never`.
6. Verifica che il container sia in esecuzione e riprende la supervisione.

| Controllo | Tempo |
|---|---|
| Verifica del filesystem durante l'attesa | Ogni 5 secondi |
| Durata massima di un ciclo di attesa del filesystem | 120 secondi |
| Nuovo tentativo dopo un errore, una dipendenza non pronta o un timeout | Dopo 60 secondi |
| Controllo dello stato Docker durante il funzionamento | Ogni 5 secondi |
| Attesa massima dell'updater per le istanze abilitate | 180 secondi |

Il supervisore continua a riprovare anche dopo il timeout. L'updater segnala le istanze ancora bloccate senza fermare i servizi ordinari già operativi. Subito dopo il boot, `blocked or waiting` può indicare che il webserver non era ancora pronto al primo tentativo.

## 7. Perché serve un bind privato

Il container riceve un riferimento al filesystem già verificato attraverso un mount intermedio.

```text
/media/arteco/Data/recording
    └── /run/hypernode-storage/<id>/data
            └── /recording_files nel container
```

Il bind privato mantiene il riferimento al filesystem originale anche se il mount iniziale viene rimosso. Il punto di appoggio sottostante è in sola lettura. Se manca il bind, il container non trova una directory scrivibile sulla root.

## 8. Comportamento nelle diverse condizioni operative

| Evento | Comportamento previsto |
|---|---|
| Disco pronto al boot | Avvio dopo i controlli. |
| Mount in ritardo o disco assente | L'istanza attende. Quando il mount corretto torna disponibile, riparte automaticamente se le dipendenze sono pronte. |
| Disco diverso sullo stesso percorso | Avvio bloccato per UUID errato. |
| Crash del recorder | Il supervisore ripete i controlli prima di ricreare il container. |
| Riavvio richiesto da agent-k | L'operazione passa dalla guard. |
| Internet assente al boot | Si usano configurazione e immagini locali. |
| Immagine locale mancante | Avvio bloccato, senza download automatico. |
| Smontaggio del percorso originale durante la registrazione | Il bind privato resta associato al filesystem verificato. |
| Guasto fisico o I/O bloccato | Se il container resta attivo, la ripresa delle scritture non è garantita. |

## 9. Integrazione con agent-k

Agent-k legge i grafi locali e li ricarica durante il monitoraggio per gestire le dipendenze e i riavvii in cascata. Se un aggiornamento del grafo è invalido, conserva l'ultimo grafo valido. All'avvio richiede un grafo disponibile.

- In modalità `guarded` sul server Linux, agent-k delega alla guard avvio, riavvio e pulizia dei log dei servizi protetti tramite `/run/hypernode-storage/control.sock`. Se la richiesta fallisce, segnala il blocco senza tentare un riavvio diretto Docker.
- In modalità `local` su Windows e macOS, l'installer usa `compose.local.yml` e salva i grafi nella cartella di agent-k, visibile nel container come `/agent-k-home/graphs`. Agent-k gestisce direttamente i container ordinari. Un'etichetta di protezione esplicita richiede sempre la guard.

## 10. Download e aggiornamenti

**Solo l'installazione e l'aggiornamento espliciti tentano il download di script, Compose e immagini.** Boot, riavvio di Docker, interventi di agent-k e recupero dopo crash o mount ritardato usano le risorse locali.

Sul percorso Linux, se il download è indisponibile si possono riutilizzare le risorse già presenti. Un Compose scaricato ma invalido fa fallire l'operazione. Se il pull fallisce, una copia dell'immagine già installata può essere riutilizzata con un avviso. Una prima installazione senza le risorse necessarie non può essere completata offline.

Fissare l'ID delle immagini protette evita che un altro progetto aggiorni un tag condiviso e cambi involontariamente la versione usata al reboot.

## 11. Comandi per il supporto

Per controllare tutte le istanze e leggere i log del boot corrente usare questi comandi.

```bash
sudo python3 /etc/.hypernode/storage-guard/guard.py check
sudo journalctl -b -u 'hypernode-storage@*' -u hypernode-storage-api.service --no-pager
```

Esempio di esito positivo su un server con recorder aggiuntivo.

```text
[StorageCheck] recording: filesystem valid; enabled=True
[StorageCheck] recording_additional-1tb-wd-recorder: filesystem valid; enabled=True
[StorageCheck] snapshot: filesystem valid; enabled=True
```

Per intervenire su una singola istanza scegliere il comando appropriato, sostituendo `recording` con il nome esatto del container.

```bash
# Riavvio controllato
sudo python3 /etc/.hypernode/storage-guard/guard.py control recording restart

# Arresto persistente anche dopo il reboot
sudo python3 /etc/.hypernode/storage-guard/guard.py control recording disable

# Riabilitazione con verifica del filesystem
sudo python3 /etc/.hypernode/storage-guard/guard.py control recording enable
```

Un semplice `docker stop` non disabilita l'istanza. Il supervisore rileva il container fermo e tenta di riavviarlo.

## 12. Verifiche svolte durante AST-7315

| Scenario | Esito |
|---|---|
| Migrazione Linux con immagini applicative legacy | Verificato |
| Reboot con disco disponibile | Verificato |
| Boot senza mount dati, simulato con `noauto` | Verificato il blocco dei recorder |
| Ripristino manuale dei mount dopo il boot | Verificata la ripartenza automatica |
| Recorder aggiuntivo e servizi su root e disco secondario nello stesso server | Verificato |
| Produzione di registrazioni e snapshot sulla macchina di test | Verificata |
| Installazione locale macOS | Verificata |
| Installazione locale Windows | Da verificare direttamente |
| Guasto fisico durante la scrittura | Da verificare |

Il controllo `check` verifica la configurazione e lo stato operativo previsto. Per completare il collaudo verificare dal client una registrazione riproducibile e uno snapshot prodotti dopo il riavvio.

## 13. Limiti della protezione

La guard non monta autonomamente i dischi dati. Il sistema operativo deve rendere disponibile il mount corretto. La guard non sposta o elimina registrazioni, non libera lo spazio già occupato per errore e non impedisce la saturazione di un disco di sistema scelto intenzionalmente.

Durante il funzionamento il supervisore verifica lo stato del container, senza eseguire prove continue di lettura e scrittura. Un processo bloccato su I/O può risultare ancora attivo. L'identificazione specifica dei volumi di rete NFS e SMB non è implementata.

## Documentazione correlata

- [Procedura di migrazione e risoluzione dei problemi](MIGRAZIONE_STORAGE_SUPPORTO.md)
- [Dettagli tecnici e collaudo Linux](STORAGE_PROTECTION.md)
- [README principale](../../README.md#storage-guard)
