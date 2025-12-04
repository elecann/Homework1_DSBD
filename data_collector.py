# data_collector_service/app.py
import os
import threading
from concurrent import futures
import time
import requests
from datetime import datetime, timedelta

# Framework REST API
from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel

# Librerie DB (SQLAlchemy)
from sqlalchemy import create_engine, Column, String, Integer, DateTime, Boolean
from sqlalchemy.orm import sessionmaker
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.sql import func
from typing import Optional

# Librerie Scheduling
from apscheduler.schedulers.background import BackgroundScheduler

# Librerie gRPC
import grpc

import services_pb2
import services_pb2_grpc


# CONFIGURAZIONE E INIZIALIZZAZIONE ---

DB_HOST = os.getenv("DB_HOST", "data_db")
DB_PORT = os.getenv("DB_PORT", "3306")
DB_USER = os.getenv("DB_USER", "myuser2")
DB_PASS = os.getenv("DB_PASSWORD", "mypassword2")
DB_NAME = os.getenv("DB_NAME", "data_db") 


# Connessione User Manager gRPC
UM_HOST = os.getenv("USER_MANAGER_GRPC_HOST", "user_manager_service")
UM_PORT = os.getenv("USER_MANAGER_GRPC_PORT", "18072")


OS_CLIENT_ID = os.getenv("OPEN_SKY_CLIENT_ID", "elecann-api-client")
OS_CLIENT_SECRET = os.getenv("OPEN_SKY_CLIENT_SECRET", "YYLrtE41wU0czOQ10EK5VNxtX53xwKEv")
OS_TOKEN_URL = "https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token"

SQLALCHEMY_DATABASE_URL = (
    f"mysql+mysqlconnector://{DB_USER}:{DB_PASS}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
)

Engine = create_engine(SQLALCHEMY_DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=Engine)
Base = declarative_base()


# MODELLI DEL DATABASE (DATA DB) ---

class Interest(Base):
    """Memorizza l'interesse di un utente per un aeroporto."""
    __tablename__ = "user_interests"
    email = Column(String(120), primary_key=True)
    airport_icao = Column(String(40), primary_key=True)
    last_updated = Column(DateTime, default=datetime.utcnow)

class FlightData(Base):
    """Memorizza i dati sui voli recuperati da OpenSky."""
    __tablename__ = "flights_data"
    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    icao24 = Column(String(20), index=True) 
    callsign = Column(String(20), nullable=True)
    airport_icao = Column(String(40), index=True)
    time_stamp = Column(DateTime, default=datetime.utcnow, index=True)
    is_arrival = Column(Boolean) # True se è un arrivo, False se è una partenza

def create_db_tables():
    max_retries = 10
    retry_delay = 5 # secondi
    for i in range(max_retries):
        try:
            Base.metadata.create_all(bind=Engine)
            print("Tabelle del Data Collector create o già esistenti.")
            return
        except Exception as e:
            print(f"ATTESA DB: Tentativo {i+1}/{max_retries}. Errore: {e}")
            time.sleep(retry_delay)
    print("FATALE: Impossibile connettersi al database dopo i tentativi.")

# LOGICA CLIENT GRPC (Verifica Utente) ---

def check_user_exists_grpc(email: str) -> bool:
    """Chiama l'RPC CheckUserExists sullo User Manager."""
    try:
        # Usa l'indirizzo e la porta definiti in docker-compose
        with grpc.insecure_channel(f'{UM_HOST}:{UM_PORT}') as channel:
            stub = services_pb2_grpc.UserManagerServiceStub(channel)
            request = services_pb2.UserRequest(email=email)
            # Timeout breve per la verifica rapida
            response = stub.CheckUserExists(request, timeout=3)
            return response.exists
    except grpc.RpcError as e:
        # Stampa l'errore (es. se lo User Manager è down)
        print(f"Errore gRPC (CheckUserExists) verso {UM_HOST}: {e}")
        return False 


# SCHEDULER (BACKGROUND JOB CICLICO) ---

# Nel file data_collector_service/app.py, nella Sezione 4 (SCHEDULER)

def get_oauth_token(client_id: str, client_secret: str) -> Optional[str]:
    import requests
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    data = {
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": client_secret
    }
    try:
        response = requests.post(OS_TOKEN_URL, headers=headers, data=data, timeout=10)
        response.raise_for_status()
        return response.json().get("access_token")
    except requests.exceptions.RequestException as e:
        print(f"Errore durante il recupero del token OAuth2: {e}")
        return None
    
def fetch_flights_from_opensky(url: str, token: str) -> list:
    import requests
    headers = {"Authorization": f"Bearer {token}"}
    try:
        response = requests.get(url, headers=headers, timeout=20)
        if response.status_code == 401:
            print("Token scaduto o non valido.")
            return []
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException as e:
        print(f" Errore nella richiesta OpenSky: {e}")
        return []
    
def fetch_flights_data():
    """
    Job ciclico: Recupera dati da OpenSky Network per gli aeroporti interessati
    usando OAuth2 (Bearer Token) invece di Basic Auth.
    """
    print(f"--- Esecuzione Job Ciclico OAuth2: {datetime.now()} ---")
    db = SessionLocal()

    # Recupera gli aeroporti unici di interesse
    unique_airports = db.query(Interest.airport_icao).distinct().all()

    # Intervallo temporale: ultime 6 ore
    now = int(time.time())
    six_hours_ago = now - 6 * 3600

    # Ottenimento token OAuth2
    token = get_oauth_token(OS_CLIENT_ID, OS_CLIENT_SECRET)
    if not token:
        print("Impossibile ottenere token OAuth2. Skip del job ciclico.")
        db.close()
        return

    for (icao,) in unique_airports:
        departures_url = f"https://opensky-network.org/api/flights/departure?airport={icao}&begin={six_hours_ago}&end={now}"
        arrivals_url   = f"https://opensky-network.org/api/flights/arrival?airport={icao}&begin={six_hours_ago}&end={now}"

        for url, is_arrival in [(departures_url, False), (arrivals_url, True)]:
            try:
                flights = fetch_flights_from_opensky(url, token)
                if flights is None:
                    print(f"   -> Nessun dato recuperato per {icao} ({'arrivi' if is_arrival else 'partenze'}).")
                    continue

                for flight in flights:
                    new_flight = FlightData(
                        icao24=flight.get('icao24'),
                        callsign=flight.get('callsign'),
                        airport_icao=icao,
                        time_stamp=datetime.fromtimestamp(
                            flight.get('lastSeen', 0) if is_arrival else flight.get('firstSeen', 0)
                        ),
                        is_arrival=is_arrival
                    )
                    db.add(new_flight)

                db.commit()
                print(f"   -> Salvati {len(flights)} voli ({'arrivi' if is_arrival else 'partenze'}) per {icao}.")

            except Exception as e:
                print(f" Errore durante il salvataggio dei dati per {icao}: {e}")
                db.rollback()

    db.close()
    print("--- Job Ciclico OAuth2 Completato ---")


scheduler = BackgroundScheduler()
# Aggiungi il job da eseguire, intervallo di 1 MINUTO + ritardo di 20 secondi all'avvio
scheduler.add_job(fetch_flights_data, 'interval', seconds=60, start_date=datetime.now() + timedelta(seconds=20)) 


# IMPLEMENTAZIONE DELLE REST API (FastAPI) ---

app = FastAPI()

class InterestCreate(BaseModel):
    email: str
    airport_icao: str

class FlightInfo(BaseModel):
    icao24: str
    callsign: Optional[str]
    time_stamp: datetime
    is_arrival: bool


# Endpoint: Aggiunta/Aggiornamento di un interesse (REST API)
@app.post("/interests", status_code=status.HTTP_201_CREATED)
def add_interest(item: InterestCreate):
    # 1. VERIFICA UTENTE TRAMITE GRPC (REQUISITO OBBLIGATORIO)
    if not check_user_exists_grpc(item.email):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail="Utente non trovato o User Manager non disponibile (gRPC)."
        )

    db = SessionLocal()
    # Aggiunge o aggiorna l'interesse
    new_interest = Interest(
        email=item.email, 
        airport_icao=item.airport_icao, 
        last_updated=datetime.utcnow()
    )
    
    db.merge(new_interest) # merge gestisce update o insert per PK composita
    db.commit()
    db.close()
    
    return {"message": f"Interesse per l'aeroporto {item.airport_icao} aggiunto/aggiornato per {item.email}."}

@app.delete("/interests/{email}", status_code=status.HTTP_200_OK)
def delete_interest(email: str):
    db = SessionLocal()
    deleted_rows = db.query(Interest).filter(Interest.email == email).delete()
    db.commit()
    db.close()

    if deleted_rows == 0:
        raise HTTPException(status_code=404, detail="Nessun interesse trovato per questo utente.")

    return {"message": f"Interessi dell'utente {email} cancellati."}

# Endpoint: Recupero dell'ultimo volo (Funzionalità aggiuntiva)
@app.get("/flights/latest/{airport_icao}")
def get_latest_flight(airport_icao: str):
    db = SessionLocal()
    
    latest_arrival = db.query(FlightData).filter(
        FlightData.airport_icao == airport_icao, 
        FlightData.is_arrival == True
    ).order_by(FlightData.time_stamp.desc()).first()
    
    latest_departure = db.query(FlightData).filter(
        FlightData.airport_icao == airport_icao, 
        FlightData.is_arrival == False
    ).order_by(FlightData.time_stamp.desc()).first()
    
    db.close()
    
    if not latest_arrival and not latest_departure:
         raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Nessun dato di volo trovato per {airport_icao}.")

    return {
        "airport": airport_icao,
        "latest_arrival_time": latest_arrival.time_stamp.isoformat() if latest_arrival else None,
        "latest_departure_time": latest_departure.time_stamp.isoformat() if latest_departure else None,
        "latest_arrival_callsign": latest_arrival.callsign if latest_arrival else None,
        "latest_departure_callsign": latest_departure.callsign if latest_departure else None,
    }

# Endpoint: Calcolo della media dei voli negli ultimi X giorni (Funzionalità aggiuntiva)
@app.get("/flights/average/{airport_icao}")
def get_average_flights(airport_icao: str, days: int = 7):
    if days <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Il numero di giorni deve essere positivo.")

    db = SessionLocal()
    start_date = datetime.utcnow() - timedelta(days=days)
    
    total_flights = db.query(FlightData).filter(
        FlightData.airport_icao == airport_icao,
        FlightData.time_stamp >= start_date
    ).count()

    average = total_flights / days
    
    db.close()
    
    return {
        "airport": airport_icao,
        "days_counted": days,
        "total_flights_in_period": total_flights,
        "average_flights_per_day": round(average, 2),
    }

@app.get("/")
def read_root():
    return {"service": "Data Collector", "status": "Running"}


# LOGICA DI AVVIO ---

@app.on_event("startup")
async def startup_event():

    # Crea le tabelleo
    create_db_tables()
    # Avvia lo scheduler per i job ciclici
    scheduler.start()