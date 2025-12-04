import os
import threading
from concurrent import futures
from datetime import datetime, timezone, time

# Framework REST API
from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel

# Librerie DB (SQLAlchemy)
from sqlalchemy import create_engine, Column, String, Boolean, DateTime
from sqlalchemy.orm import sessionmaker, declarative_base
from sqlalchemy.exc import IntegrityError 


# Librerie gRPC
import grpc
import services_pb2
import services_pb2_grpc

# CONFIGURAZIONE DEL DATABASE ---

# Recupera le variabili d'ambiente da docker-compose.yml
DB_HOST = os.getenv("DB_HOST", "user_db")
DB_PORT = os.getenv("DB_PORT", "3306")
DB_USER = os.getenv("DB_USER", "myuser")
DB_PASS = os.getenv("DB_PASSWORD", "mypassword")
DB_NAME = os.getenv("DB_NAME", "user_db") 


SQLALCHEMY_DATABASE_URL = (
    f"mysql+mysqlconnector://{DB_USER}:{DB_PASS}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
)

Engine = create_engine(SQLALCHEMY_DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=Engine)
Base = declarative_base()


# MODELLO DEL DATABASE (USER DB) ---

class User(Base):
    """Definizione del modello Utente."""
    __tablename__ = "users" 
    
    # *** IMPLEMENTAZIONE AT-MOST-ONCE: email è la chiave primaria ***
    email = Column(String(120), primary_key=True, index=True, unique=True)
    name = Column(String(100), index=True, nullable=True)
    
# Crea la tabella nel DB (se non esiste)
def create_db_tables():
    # Loop per riprovare la connessione, essenziale in Docker Compose
    max_retries = 10
    retry_delay = 5 # secondi
    for i in range(max_retries):
        try:
            Base.metadata.create_all(bind=Engine)
            print("Tabelle del DB utente create o già esistenti.")
            return
        except Exception as e:
            print(f"ATTESA DB: Tentativo {i+1}/{max_retries}. Errore: {e}")
            time.sleep(retry_delay)
    print("FATALE: Impossibile connettersi al database dopo i tentativi.")


# IMPLEMENTAZIONE DEL SERVER GRPC ---

class UserManagerServicer(services_pb2_grpc.UserManagerServiceServicer):
    """Implementa l'RPC CheckUserExists."""
    
    def CheckUserExists(self, request, context):
        db = SessionLocal()
        user = db.query(User).filter(User.email == request.email).first()
        db.close()
        
        # Restituisce il messaggio UserResponse generato da services.proto
        return services_pb2.UserResponse(exists=user is not None)


def serve_grpc():
    GRPC_PORT = os.getenv('USER_MANAGER_GRPC_PORT', '18072')
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
    services_pb2_grpc.add_UserManagerServiceServicer_to_server(
        UserManagerServicer(), server
    )
    server.add_insecure_port(f"[::]:{GRPC_PORT}")
    server.start()
    print(f"gRPC Server avviato su porta {GRPC_PORT}")
    server.wait_for_termination()


# IMPLEMENTAZIONE DELLE REST API (FastAPI) ---

app = FastAPI()

class UserCreate(BaseModel):
    email: str
    name: str
    request_id: str

class ProcessedRequest(Base):
    __tablename__ = "processed_requests"
    request_id =Column(String(36), primary_key=True)
    result = Column(String (100))
    created_at=Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

Base.metadata.create_all(bind=Engine)

# Endpoint per la Registrazione di un Utente (REST API)
@app.post("/users/register", status_code=status.HTTP_201_CREATED)
def register_user(request_data:UserCreate):
    db = SessionLocal()
    # Preleva request_id inviato dal client
    req_id = request_data.request_id
    email = request_data.email
    name = request_data.name

    cached = db.query(ProcessedRequest).filter_by(request_id=req_id).first()
    if cached:
        db.close()
        return {"msg": cached.result}  # ritorna esito salvato senza rielaborare

    # Controlla se l’email è già registrata
    user = db.query(User).filter_by(email=email).first()
    if user:
        result = "utente già registrato"
        status = 400
    else:
        user = User(email=email, name=name)
        db.add(user)
        result = "utente registrato"
        status = 201

    # Salva request_id + esito nella cache
    processed = ProcessedRequest(request_id=req_id, result=result)
    db.add(processed)
    db.commit()
    db.close()

    return {"msg": result}, status


# Endpoint per la Cancellazione di un Utente (REST API)
@app.delete("/users/{email}", status_code=status.HTTP_200_OK)
def delete_user(email: str):
    db = SessionLocal()
    user_to_delete = db.query(User).filter(User.email == email).first()
    
    if user_to_delete is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Utente non trovato.")
    
    db.delete(user_to_delete)
    db.commit()
    db.close()
    return {"message": f"Utente {email} cancellato con successo."}


# LOGICA DI AVVIO ---

@app.on_event("startup")
async def startup_event():
   
    # Crea le tabelle
    create_db_tables()
    # Avvia il server gRPC in un thread separato
    threading.Thread(target=serve_grpc, daemon=True).start()

@app.get("/")
def read_root():
    return {"service": "User Manager", "status": "Running"}