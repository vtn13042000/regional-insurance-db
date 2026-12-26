# Regional insurance DB - make targets (plan section 7).
# Every target reads the deployment map from $(DEPLOY). A target that belongs to a specific
# machine forwards itself over SSH when run elsewhere (scripts/ridb.sh does the dispatch).
#
#   make all                      ./build.sh $(DEPLOY): clean machines -> running system
#   make up MACHINE=X             start the services placed on X, wait for SELECT 1
#   make down [MACHINE=X]         stop every machine's services (volumes kept)
#   make reset [MACHINE=X]        like down, and delete the data volumes (all data is lost)
#   make stop STATION=s           stop one station (D8), on whichever machine hosts it
#   make start STATION=s          start it again, wait for SELECT 1
#   make ps [MACHINE=X]           container status per machine
#   make ping                     SELECT 1 to every station, from central's host and container
#   make probe                    minimal FDW link central -> north, south (transport check)
#   make describe                 print the resolved placement
#   make sync MACHINE=X           copy the checkout to X (tar over SSH)
#   make data [SIZE=mini|lab]     run the instructor's generator (sha256 checked) -> data/<size>/
#   make load [SIZE=mini|lab]     split into fragments, rebuild reference + 3 stations from empty
#   make loaded [SIZE=mini|lab]   exit 0 if a complete load of that size is in place (build.sh rerun)
#   make link                     postgres_fdw servers, foreign schemas, all_<table> views on central
#   make check [GROUP=name]       verification (plan section 4); nonzero exit on any failure
#   make query Q=1..5|4,5|all [ON=s]  run queries, print rows, compare with the reference
#                                 (Q3: OFFICE=id MONTH=YYYY-MM override; EXPLAIN=1 ANALYZE=1 SQL=1)
#   make delay-on | delay-off     30 ms netem in central's container towards other machines' stations
#   make delay-status             delay state + probe (direct, postgres_fdw, host, ssh round trips)
#   make bench                    delay off/on timings of Q1-Q5 -> results/ (csv, explain, metrics)
#   make entry                    entry UI on central's machine: http://<A>:<entry port>/ (+ JSON API)
#   make dash                     dashboard on central's machine: http://<A>:<dash port>/

DEPLOY  ?= deploy.toml
MACHINE ?=
STATION ?=
SIZE    ?=
export DEPLOY SIZE

RIDB := scripts/ridb.sh

# Targets of later tasks. A task that implements one removes it from this list and adds
# its recipe; build.sh runs only implemented targets (`make implemented T=x`).
NOT_IMPLEMENTED :=

.PHONY: all up down reset stop start ps ping probe describe sync implemented help \
        data load loaded link check query bench delay-on delay-off delay-status entry dash

# data/load/link/check run in the python 3.12 tools container on central's machine
# (forwarded over SSH from elsewhere). SIZE defaults to [project] size in $(DEPLOY).
# These recipes end with </dev/null: none of them reads input, and the container client would
# otherwise drain lines typed or pasted ahead in the terminal for the next command.
TOOLS_CENTRAL := $(RIDB) on-central scripts/ridb.sh tools python -m
SIZE_ARG = $(if $(SIZE),--size $(SIZE))
GROUP ?=
Q ?=
ON ?=
OFFICE ?=
MONTH ?=
EXPLAIN ?=
ANALYZE ?=
SQL ?=

help:
	@sed -n '2,/^$$/p' Makefile | sed 's/^# \{0,1\}//'

all:
	./build.sh $(DEPLOY)

up:
	@$(RIDB) up $(MACHINE)

down:
	@$(RIDB) down $(MACHINE)

# down and delete the data volumes (used by build.sh --reset)
reset:
	@$(RIDB) reset $(MACHINE)

stop:
	@$(RIDB) stop $(STATION)

start:
	@$(RIDB) start $(STATION)

ps:
	@$(RIDB) ps $(MACHINE)

ping:
	@$(RIDB) ping

probe:
	@$(RIDB) probe

describe:
	@python3 ridb/config.py describe

sync:
	@test -n "$(MACHINE)" || { echo "usage: make sync MACHINE=X"; exit 2; }
	@$(RIDB) sync $(MACHINE)

data:
	@$(TOOLS_CENTRAL) ridb.data $(SIZE_ARG) </dev/null

load:
	@$(TOOLS_CENTRAL) ridb.load $(SIZE_ARG) </dev/null

loaded:
	@$(TOOLS_CENTRAL) ridb.loaded $(SIZE_ARG) </dev/null

link:
	@$(TOOLS_CENTRAL) ridb.link </dev/null

check:
	@$(TOOLS_CENTRAL) ridb.check $(if $(GROUP),--group "$(GROUP)") </dev/null

# make query Q=1..5|4,5|all [ON=station] [OFFICE=id MONTH=YYYY-MM] [EXPLAIN=1] [ANALYZE=1] [SQL=1]
query:
	@test -n "$(Q)" || { echo "usage: make query Q=1..5|4,5|all [ON=station] [OFFICE=id MONTH=YYYY-MM] [EXPLAIN=1] [ANALYZE=1] [SQL=1]"; exit 2; }
	@$(TOOLS_CENTRAL) ridb.query "$(Q)" $(if $(ON),--on "$(ON)") $(if $(OFFICE),--office "$(OFFICE)") \
	  $(if $(MONTH),--month "$(MONTH)") $(if $(EXPLAIN),--explain) $(if $(ANALYZE),--analyze) $(if $(SQL),--sql) </dev/null

bench:
	@$(RIDB) bench

delay-on:
	@$(RIDB) delay on

delay-off:
	@$(RIDB) delay off

delay-status:
	@$(RIDB) delay status

entry:
	@$(RIDB) app entry

dash:
	@$(RIDB) app dash

# exit 0 if target T has a real implementation
implemented:
	@case " $(NOT_IMPLEMENTED) " in *" $(T) "*) exit 1 ;; esac
