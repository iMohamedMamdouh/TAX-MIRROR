import os

# Unit tests never download or load the 2 GB bge-m3 model.
os.environ.setdefault("EMBEDDING_BACKEND", "hashing")
os.environ.setdefault("EMBEDDING_PRELOAD", "false")
