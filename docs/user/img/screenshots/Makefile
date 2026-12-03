SHOTSCRAPER = uvx --from shot-scraper shot-scraper
SHOT_BROWSER ?= chromium

COMMUNITY_AUTH = auth-community.json
BUSINESS_AUTH = auth-business.json
RENDERED := build
# --fail: stop on pages with errors, like a wrong ID or Cloudflare's rate limit (429)
MULTI = $(SHOTSCRAPER) multi -b $(SHOT_BROWSER) --no-clobber --log-console --fail

all: community business

clean:
	-rm -r build
	-rm auth-*.json

install:
	$(SHOTSCRAPER) install -b chromium

auth-business.json:
	@echo "Authenticate as the rtfd-qa user with a GitHub connected account"
	$(SHOTSCRAPER) auth -b $(SHOT_BROWSER) https://app.readthedocs.com/accounts/login/ $@
auth-community.json:
	@echo "Authenticate as the rtfd-qa user with a GitHub connected account"
	$(SHOTSCRAPER) auth -b $(SHOT_BROWSER) https://app.readthedocs.org/accounts/login/ $@

# Insert helpers.js into entries that use ${HELPERS}.
$(RENDERED)/%.yml: %.yml helpers.js Makefile
	@mkdir -p $(@D)
	HELPERS="$$(sed '2,$$s/^/    /' helpers.js)" \
		envsubst '$$HELPERS' < $< > $@

community: $(RENDERED)/community.yml $(RENDERED)/community-retina.yml $(COMMUNITY_AUTH)
	$(MULTI) --auth $(COMMUNITY_AUTH) $(RENDERED)/community.yml
	$(MULTI) --auth $(COMMUNITY_AUTH) --retina $(RENDERED)/community-retina.yml

business: $(RENDERED)/business.yml $(BUSINESS_AUTH)
	$(MULTI) --auth $(BUSINESS_AUTH) $(RENDERED)/business.yml

.PHONY: all clean install community business
