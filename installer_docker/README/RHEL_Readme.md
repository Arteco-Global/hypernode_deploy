# Rilascio di uSS su RHEL

> Guida rapida per generare, distribuire e avviare il Compose di uSS su Red Hat
> Enterprise Linux (RHEL).

## In breve

| Configurazione | Valore da usare |
| --- | --- |
| Compose Creator | [Apri il tool](https://arteco-global.github.io/hypernode_compose_creator/) |
| Branch di deploy | `docker_update_for_RHEL` |
| Tag immagini | `latest` |
| Porta pubblica richiesta | `443` |

## Prerequisiti host

Prima di procedere, verificare che la macchina disponga di:

- RHEL o Oracle Linux;
- Docker Engine attivo;
- Docker Compose v2;
- indirizzo IP statico, preferibilmente configurato prima del deploy;
- `chronyd` o NTP attivo, con timezone corretta;
- DNS funzionante e accesso a Docker Hub;
- accesso dalla rete host alla rete delle telecamere per i servizi `camera` e
  `metadata`;
- spazio libero sufficiente per immagini, volumi e log dei container.

## 1. Generare il Compose

Nel [uSS Compose Creator](https://arteco-global.github.io/hypernode_compose_creator/) configurare i seguenti campi.

### Deploy

- Selezionare il branch `docker_update_for_RHEL` e il tag `latest`.
- Impostare nome server, fuso orario e porta SSL. La porta SSL non può essere
  modificata in seguito.
- Lasciare il `machine-id` predefinito. Cambiarlo solo per una nuova istanza
  esterna, ad esempio storage o recording: ogni istanza deve avere un ID unico.

### Connection

Modificare esclusivamente **Server IP**, inserendo l'indirizzo IP locale del
server. Non modificare gli altri parametri di connessione.

Le credenziali di RabbitMQ e MongoDB possono essere modificate solo se vengono
salvate prima della modifica.

### Volumes

Configurare i volumi in base allo spazio necessario per registrazioni e
snapshot. I servizi `recording` e `snapshot` richiedono bind mount dedicati.

> **Importante:** avviare `recording` e `snapshot` solo dopo che i dischi dati
> sono disponibili a livello di sistema operativo.

> **Nota systemd:** per `recording` e `camera` l'avvio sarà gestito da unità
> systemd dedicate. `recording` deve attendere il mount del disco dati; `camera`
> deve attendere la disponibilità della rete delle telecamere. Evitare l'avvio
> manuale dei due container con `docker compose up`.

Esempio di bind mount per le registrazioni:

```yaml
volumes:
  - type: bind
    source: /opt/recordings
    target: /recording_files
    bind:
      create_host_path: true
      selinux: Z
```

Usare o rimuovere `selinux: Z` in base alla policy SELinux dell'host. Se due
container scrivono sullo stesso disco, l'etichetta `Z` può causare incompatibilità.

### License

Compilare i campi con i dati della licenza. La licenza non è obbligatoria in
questa fase e può essere modificata successivamente dal Configurator.

## 2. Distribuire e autenticare l'host

1. Salvare il file Compose generato sulla macchina host.
2. Autenticarsi a Docker Hub per scaricare le immagini private:

   ```bash
   printf '%s' 'TOKEN_GITHUB_FORNITO' | \
     docker login -u artecoglobalcompany --password-stdin
   ```

## Volumi persistenti

| Volume | Container | Destinazione nel container |
| --- | --- | --- |
| `mongodb_data` | `database` | `/data/db` |
| `mongodb_config` | `database` | `/data/configdb` |
| `rabbitmq_data` | `messagebroker` | `/var/lib/rabbitmq` |
| `gateway_config` | `gateway` | `/data/gateway` |
| `coretrust_config` | `coretrust` | `/data/coretrust` |
| `arteco_exports` | `export` | `/home/node/arteco-export-service/exports` |
| `hypernode_security_shared_files` | `coretrust`, `portbroker` | `/ssl` |

### Indicazioni per backup e recupero

- **MongoDB:** `mongodb_data` e `mongodb_config` contengono dati persistenti;
  includerli nel piano di backup.
- **RabbitMQ:** `rabbitmq_data` può essere rigenerato dopo un riavvio.
- **Gateway:** `gateway_config` contiene i backup periodici della configurazione
  del server; è consigliato includerlo nel backup.
- **Export:** `arteco_exports` contiene i file video esportati, eliminati
  automaticamente secondo la configurazione applicativa.
- **Certificati:** `hypernode_security_shared_files` contiene i certificati SSL
  condivisi tra gli applicativi.

## Porte esposte sull'host

| Porta host | Porta container | Servizio | Protocollo | Funzione |
| --- | --- | --- | --- | --- |
| `27017` | `27017` | `database` | TCP | MongoDB |
| `5672` | `5672` | `messagebroker` | TCP | RabbitMQ (AMQP) |
| `5500` | `5500` | `export` | TCP | Export Service |
| `8181` | `80` | `webserver` | TCP | Web server HTTP |
| `443` | `443` | `portbroker` | TCP | HTTPS |

> **Esposizione esterna:** pubblicare solo la porta `443`, eventualmente
> mappandola su una diversa porta pubblica. Le altre porte sono destinate alla
> comunicazione interna fra i container e non richiedono un mapping pubblico.

## Verifica finale

L'installazione può essere considerata operativa quando tutti i container sono
in stato `running`:

```bash
docker compose ps
```

Aprire quindi `https://<ip-server>:443` in un browser. Deve comparire la pagina
di login del Configurator. Provare ad accedere con le credenziali iniziali:

| Campo | Valore |
| --- | --- |
| Username | `admin` |
| Password | `admin` |

Come collaudo finale, riavviare la macchina oppure tutti i container e
verificare che il sistema riparta correttamente, rispettando i requisiti di
disponibilità dei dischi e della rete delle telecamere.


