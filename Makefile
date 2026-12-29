# Shortcuts for ./corral. DIR is the project to mount; without it, it is the git
# repository this folder is in.
#   make go DIR=~/code/my-project
#   make start DIR=~/code/my-project ALLOW="pypi.org files.pythonhosted.org"

.PHONY: help go start up down status build rebuild install test
.DEFAULT_GOAL := help

CORRAL := "$(CURDIR)/corral"
DIR    ?=
ALLOW  ?=
WHERE   = $(if $(DIR),--workspace "$(DIR)")
OPTIONS = $(WHERE) $(foreach host,$(ALLOW),--allow $(host)) $(if $(NO_FIREWALL),--no-firewall)

help:
	@echo "make go        Open a shell in the box, WITHOUT the firewall"
	@echo "make start     Open a shell in the box, with the firewall"
	@echo "make up        Start the box without opening a shell (NO_FIREWALL=1 for no firewall)"
	@echo "make down      Remove the box (logins, history and settings are kept)"
	@echo "make status    List every box on this machine"
	@echo "make build     Build the image"
	@echo "make rebuild   Build the image from scratch, with the newest Claude Code"
	@echo "make install   Put the corral command in ~/.local/bin"
	@echo "make test      Run corral's own tests"
	@echo ""
	@echo "DIR=path mounts another project; ALLOW=\"host1 host2\" opens the firewall for more hosts."

go:
	@$(CORRAL) $(WHERE) --no-firewall

start:
	@$(CORRAL) $(OPTIONS)

up:
	@$(CORRAL) up $(OPTIONS)

down:
	@$(CORRAL) down $(WHERE)

status:
	@$(CORRAL) status

build:
	@$(CORRAL) build

rebuild:
	@$(CORRAL) build --no-cache

install:
	@mkdir -p "$(HOME)/.local/bin"
	@ln -sfn $(CORRAL) "$(HOME)/.local/bin/corral"
	@echo "Installed ~/.local/bin/corral (make sure ~/.local/bin is on your PATH)"

test:
	@python3 -m pytest tests -q
