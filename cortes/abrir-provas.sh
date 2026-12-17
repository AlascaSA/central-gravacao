#!/bin/sh
# abrir-provas.sh RUN pasta: baixa e abre as provas de uma rodada (a chave fica só nesta máquina)
set -e
mkdir -p "$2"; gh run download -R AlascaSA/central-gravacao "$1" -n provas -D "$2/.t"
openssl pkeyutl -decrypt -inkey ~/.config/robo-cortes/chave.pem -pkeyopt rsa_padding_mode:oaep -in "$2/.t/provas.key" -out "$2/.t/k"
openssl enc -d -aes-256-cbc -pbkdf2 -in "$2/.t/provas.enc" -pass file:"$2/.t/k" | tar xz -C "$2"
rm -rf "$2/.t"; ls "$2/provas"
