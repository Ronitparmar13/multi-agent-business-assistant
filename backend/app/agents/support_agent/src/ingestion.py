
import re
import fitz
import chromadb
from pathlib import Path
from langchain_text_splitters import RecursiveCharacterTextSplitter
from chromadb.utils.embedding_functions import SentenceTransformerEmbeddingFunction


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "Data"
CHROMA_DIR = BASE_DIR / "chroma_db"

COLLECTION_NAME = "novatech_support"
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

embedding_function = SentenceTransformerEmbeddingFunction(
    model_name=EMBEDDING_MODEL
)

client = chromadb.PersistentClient(path=str(CHROMA_DIR))

collection = client.get_or_create_collection(
    name=COLLECTION_NAME,
    embedding_function=embedding_function
)

splitter = RecursiveCharacterTextSplitter(
    chunk_size=800,
    chunk_overlap=150
)


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def extract_pdf(pdf_path: Path) -> list:
    pages = []

    with fitz.open(pdf_path) as pdf:
        for page_number, page in enumerate(pdf, start=1):
            text = clean_text(page.get_text("text"))

            if text:
                pages.append({
                    "text": text,
                    "page": page_number
                })

    return pages


def process_pdf(pdf_path: Path) -> tuple:
    ids, documents, metadatas = [], [], []

    for page in extract_pdf(pdf_path):
        chunks = splitter.split_text(page["text"])

        for chunk_index, chunk in enumerate(chunks):
            ids.append(
                f"{pdf_path.stem}_page{page['page']}_chunk{chunk_index}"
            )
            documents.append(chunk)
            metadatas.append({
                "source": pdf_path.name,
                "page": page["page"],
                "chunk_index": chunk_index
            })

    return ids, documents, metadatas


def store_chunks(ids: list, documents: list, metadatas: list):
    batch_size = 100

    for start in range(0, len(documents), batch_size):
        end = start + batch_size

        collection.upsert(
            ids=ids[start:end],
            documents=documents[start:end],
            metadatas=metadatas[start:end]
        )


def ingest_documents():
    pdf_files = sorted(DATA_DIR.glob("*.pdf"))

    if not pdf_files:
        print("No PDF files found in Data folder.")
        return

    total_chunks = 0

    for pdf_path in pdf_files:
        try:
            ids, documents, metadatas = process_pdf(pdf_path)

            if not documents:
                print(f"No extractable text: {pdf_path.name}")
                continue

            store_chunks(ids, documents, metadatas)
            total_chunks += len(documents)

            print(f"{pdf_path.name}: {len(documents)} chunks stored")

        except Exception as error:
            print(f"Error processing {pdf_path.name}: {error}")

    print(f"\nIngestion completed. Total chunks processed: {total_chunks}")
    print(f"Total chunks in ChromaDB: {collection.count()}")


if __name__ == "__main__":
    ingest_documents()
