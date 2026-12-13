# Regional insurance DB - make targets (plan section 7).
# Every target reads the deployment map from $(DEPLOY). A target that belongs to a specific
# machine forwards itself over SSH when run elsewhere (scripts/ridb.sh does the dispatch).
#
#   make all                      ./build.sh $(DEPLOY): clean machines -> running system
#   make up MACHINE=X             start the services placed on X, wait for SELECT 1
#   make down [MACHINE=X]         stop every machine's services (volumes kept)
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
#   make bench delay-on delay-off (T3)    make entry dash (T4)

DEPLOY  ?= deploy.toml
MACHINE ?=
STATION ?=
SIZE    ?=
export DEPLOY SIZE

RIDB := scripts/ridb.sh

# Targets of later tasks. A task that implements one removes it from this list and adds
# its recipe; build.sh runs only implemented targets (`make implemented T=x`).
NOT_IMPLEMENTED := bench delay-on delay-off entry dash
owner_bench := T3
owner_delay-on := T3
owner_delay-off := T3
owner_entry := T4
owner_dash := T4

.PHONY: all up down reset stop start ps ping probe describe sync implemented help \
        data load loaded link check $(NOT_IMPLEMENTED)

# data/load/link/check run in the python 3.12 tools container on central's machine
# (forwarded over SSH from elsewhere). SIZE defaults to [project] size in $(DEPLOY).
TOOLS_CENTRAL := $(RIDB) on-central scripts/ridb.sh tools python -m
SIZE_ARG = $(if $(SIZE),--size $(SIZE))
GROUP ?=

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
	@$(TOOLS_CENTRAL) ridb.data $(SIZE_ARG)

load:
	@$(TOOLS_CENTRAL) ridb.load $(SIZE_ARG)

loaded:
	@$(TOOLS_CENTRAL) ridb.loaded $(SIZE_ARG)

link:
	@$(TOOLS_CENTRAL) ridb.link

check:
	@$(TOOLS_CENTRAL) ridb.check $(if $(GROUP),--group "$(GROUP)")

# exit 0 if target T has a real implementation
implemented:
	@case " $(NOT_IMPLEMENTED) " in *" $(T) "*) exit 1 ;; esac

$(NOT_IMPLEMENTED):
	@echo "make $@: not implemented yet ($(owner_$@))" >&2; exit 2
