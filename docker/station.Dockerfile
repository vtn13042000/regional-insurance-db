FROM postgres:18
# iproute2 provides tc, used to inject the 30 ms delay on the coordinator's links.
RUN apt-get update && apt-get install -y --no-install-recommends iproute2 && rm -rf /var/lib/apt/lists/*
