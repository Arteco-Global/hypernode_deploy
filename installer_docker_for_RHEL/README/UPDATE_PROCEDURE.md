# Update Procedure

Questo documento riassume le modalità di update e la gestione dei file `.log` di env.
Gli esempi di comando vanno eseguiti dalla cartella `hypernode_deploy` dell’host,
dove gli script si trovano direttamente (`./native_update.sh` e
`./native_service_update.sh`).

## Panoramica rapida

Ci sono due scenari principali:

1. **Update intera suite (Gateway Mode)**  
   Usa `native_update.sh` oppure `installer.sh` in modalità update per la suite completa.

2. **Update servizi accessori (Runner Mode)**  
   Usa `native_service_update.sh` per ricostruire il servizio + database partendo dal compose specifico.

## File env e log: dove sono e come si chiamano

`native_update.sh` e la disinstallazione completa tramite `installer.sh` (opzioni
`99` e `666`) rimuovono dal crontab di root le voci attive del vecchio
`run-hypernode-update-check.sh` con marker finale `# hypernode-update-check`,
anche se lo script non è più presente. Le altre voci restano invariate.
Se il crontab non è presente non viene modificato nulla; un errore nella cleanup
viene segnalato senza interrompere l'aggiornamento o la disinstallazione.

Durante install/update vengono salvate le variabili in un file `.log`:

- **Suite**: `.hypernode-install-env.log`
- **Servizi accessori**: `.hypernode-install-<PROCESS_NAME>-env.log`
  - esempio: `.hypernode-install-additional-aux31-env.log`

In tutti i file `.log` viene aggiunta anche la variabile:

- `MACHINE` (identificativo univoco della macchina)

Il file viene salvato:

- in `.` (directory corrente)
- e replicato in `/etc/.hypernode/`

Quando possibile, viene salvata anche una copia originale:

- `/etc/.hypernode/<nome_file>.original`

## Identificativo macchina (MACHINE)

Tutti gli script di install/update assicurano la presenza di un identificativo
stabile della macchina:

- file: `/etc/.hypernode/machine.json` (fallback: `./machine.json`)
- contenuto: `{"MACHINE":"<uuid>"}` (UUID generato automaticamente)
- la variabile `MACHINE=` viene scritta nei file `.log` e passata ai container

## Recupero env quando il file non esiste

Per la **suite**, `native_update.sh`:

- Se l’env manca, prova a scaricare ed eseguire `recreate_env_file.sh`.
- Se tutto va bene, crea un file `_restored_hypernode-install-env.log`
  e lo rinomina in `.hypernode-install-env.log`.

Per i **servizi accessori**, `native_service_update.sh`:

- controlla i container in esecuzione (`docker ps`).
- filtra i container il cui nome inizia con `database-for-`.
- per gli altri, prende il nome dopo il primo `_` e cerca
  `.hypernode-install-<nome>-env.log` in `.` o `/etc/.hypernode/`.
- se manca un file per un container attivo, l’update si ferma con errore.
- se `machine.json` non esiste, viene creato e il valore `MACHINE` è aggiunto ai `.log`.

## Update intera suite

### Opzione A: `native_update.sh`

```bash
sudo ./native_update.sh --env-file .hypernode-install-env.log
```

Caratteristiche principali:

- scarica i compose dal repo GitHub (`installer_docker_for_RHEL/composes`)
- ricostruisce database e servizi della suite
- sincronizza l’env in `/etc/.hypernode/`
- se manca l’env, prova a ricostruirlo

### Opzione B: `installer.sh` (modalità update suite)

```
INSTALL_OPTION = 8
```

In questa modalità l’installer fa un update completo della suite.

## Update servizi accessori

Usare sempre **`native_service_update.sh`**.

```bash
sudo ./native_service_update.sh
```

Caratteristiche principali:

- ricostruisce **database + servizio** dal compose specifico
- usa le variabili già valorizzate nell’env file
- non usa il compose della suite (`server`) per evitare conflitti

Se vuoi aggiornare **solo un servizio** specifico:

```bash
sudo ./native_service_update.sh \
  --env-file .hypernode-install-additional-aux31-env.log
```

Se `INSTALL_OPTION` non è presente o non è coerente:

```bash
sudo ./native_service_update.sh \
  --env-file .hypernode-install-additional-aux31-env.log \
  --service camera
```

Servizi supportati:

- `camera`
- `auth`
- `event`
- `storage`
- `snapshot`
- `recording`
- `metadata`

## Variabili richieste (servizi accessori)

Queste variabili **devono** essere valorizzate nell’env:

Generali:

- `DOCKER_TAG`
- `MACHINE`
- `PROCESS_NAME`
- `DB_NAME`
- `DB_PORT`
- `RMQ`
- `GRI`

Volumi obbligatori (se il servizio li usa):

- `RECORDING_PATH` per `recording`
- `SNAPSHOT_PATH` per `snapshot`
- `STORAGE_PATH` per `storage`

Se questi path sono vuoti, Docker Compose fallisce con errori simili a:

```
invalid spec: :/recording_files: empty section between colons
```

Se questi path puntano a device o pseudo-filesystem host, l'update fallisce con
errori di mount simili a:

```
Error response from daemon: error while creating mount source path '/dev/sdb2/snapshot': mkdir /dev/sdb2: file exists
```

Esempi di valori non validi:

- `/dev/sdb2/snapshot`
- `/dev/nvme0n1p1/recording`
- `/proc/...`
- `/sys/...`

Usa sempre una directory reale su un filesystem montato, ad esempio:

- `/mnt/data/snapshot`
- `/mnt/data/recording`
- `/mnt/data/storage`

## Note operative

- I compose vengono scaricati dal branch `main` (override con `--deploy-branch`).
- Entrambi gli script sincronizzano l’env in `/etc/.hypernode/`.
- `native_update.sh` ricrea prima i servizi core della suite; se
  `RECORDING_PATH` o `SNAPSHOT_PATH` non sono validi, `recording` e `snapshot`
  vengono saltati con warning, ma `webserver` e `portbroker` possono comunque
  essere rialzati.
- Se l’update riguarda la suite, **non** usare `native_service_update.sh`.
- Se l’update riguarda un servizio accessorio, **non** usare `native_update.sh`
  (usa il compose della suite e può fallire se mancano path/variabili).

## Esempi rapidi

Suite:

```bash
sudo ./native_update.sh --env-file .hypernode-install-env.log
```

Servizi accessori (tutti quelli in esecuzione):

```bash
sudo ./native_service_update.sh
```

Servizio accessorio singolo:

```bash
sudo ./native_service_update.sh \
  --env-file .hypernode-install-additional-aux31-env.log
```

## Download manuale degli script di update

Eseguire questi comandi dalla cartella `hypernode_deploy` della macchina host:
gli script sono direttamente in questa cartella, senza la sottocartella
`installer_docker`. Il prefisso `installer_docker_for_RHEL/` resta negli URL perché è il
percorso nel repository. Impostare `BRANCH` al branch concordato per il rilascio.

```bash
BRANCH=main
BASE="https://raw.githubusercontent.com/Arteco-Global/hypernode_deploy/refs/heads/${BRANCH}/installer_docker"

wget -q -O ./native_update.sh "${BASE}/native_update.sh"
wget -q -O ./native_service_update.sh "${BASE}/native_service_update.sh"
chmod +x ./native_update.sh ./native_service_update.sh
```

## Protezione storage recording/snapshot

I native updater installano il controllo host dei filesystem e la cache locale.
Avvio, restart e recovery non scaricano nuove versioni. Per prerequisiti di release,
UUID espliciti del disco di sistema e procedure operative vedere
[STORAGE_PROTECTION.md](STORAGE_PROTECTION.md). L'immagine agent-k compatibile deve
essere pubblicata prima degli script di deployment.

Procedura operativa per il supporto, inclusi i casi «Cosa fare se…»:
[MIGRAZIONE_STORAGE_SUPPORTO.md](MIGRAZIONE_STORAGE_SUPPORTO.md).
