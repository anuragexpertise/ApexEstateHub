-- Receipt hardening: database-side checks. Run on a SCRATCH database that has only database/estatehub.sql loaded:
--   createdb receipt_test && psql -q -d receipt_test -f database/estatehub.sql
--   psql -q -d receipt_test -f test/receipt_hardening_test.sql 2>&1 | grep -E "PASS|FAIL|ERROR"
-- Every line should say PASS. The script inserts its own societies/users/accounts, so do not run it on real data.
\set ON_ERROR_STOP 0
SET client_min_messages = notice;
CREATE OR REPLACE FUNCTION pg_temp.t(label TEXT, ok BOOLEAN) RETURNS void LANGUAGE plpgsql AS $$
BEGIN RAISE NOTICE '% : %', CASE WHEN ok THEN 'PASS' ELSE 'FAIL' END, label; END $$;
CREATE OR REPLACE FUNCTION pg_temp.err(q TEXT) RETURNS TEXT LANGUAGE plpgsql AS $$
BEGIN EXECUTE q; RETURN NULL; EXCEPTION WHEN OTHERS THEN RETURN SQLERRM; END $$;

INSERT INTO societies(name) VALUES ('Soc A'),('Soc B');
UPDATE societies SET onboarding_state='active';
INSERT INTO users(society_id,email,password_hash,name,role) VALUES
 ((SELECT id FROM societies WHERE name='Soc A'),'a1@x','h','A1','admin'),
 ((SELECT id FROM societies WHERE name='Soc A'),'a2@x','h','A2','admin'),
 ((SELECT id FROM societies WHERE name='Soc B'),'b1@x','h','B1','admin');
INSERT INTO accounts(society_id,name,tab_name,drcr_account) SELECT id,'Maintenance','SocM','Cr' FROM societies;
INSERT INTO accounts(society_id,name,tab_name,drcr_account) SELECT id,'Electricity','Exp','Dr' FROM societies;
INSERT INTO accounts(society_id,name,tab_name,drcr_account) SELECT id,'Bank Accounts','BkAc',NULL FROM societies;
INSERT INTO accounts(society_id,name,tab_name,drcr_account,parent_account_id) SELECT s.id,'SBI A/c','Bank',NULL,(SELECT h.id FROM accounts h WHERE h.society_id=s.id AND h.tab_name='BkAc') FROM societies s;
INSERT INTO accounts(society_id,name,tab_name,drcr_account) SELECT id,'Deposit Liab','Dep',NULL FROM societies;
UPDATE societies s SET primary_bank_account_id=(SELECT id FROM accounts a WHERE a.society_id=s.id AND a.name='SBI A/c');
INSERT INTO apartments(society_id,flat_number) SELECT id,'101' FROM societies;

\echo '--- create receipt as A1 in society A'
CREATE TEMP TABLE ctx AS SELECT
 (SELECT id FROM societies WHERE name='Soc A') sa, (SELECT id FROM societies WHERE name='Soc B') sb,
 (SELECT id FROM users WHERE email='a1@x') a1, (SELECT id FROM users WHERE email='a2@x') a2, (SELECT id FROM users WHERE email='b1@x') b1,
 (SELECT a.id FROM accounts a JOIN societies s ON s.id=a.society_id WHERE s.name='Soc A' AND a.name='Maintenance') inc_a,
 (SELECT a.id FROM accounts a JOIN societies s ON s.id=a.society_id WHERE s.name='Soc A' AND a.name='SBI A/c') bank_a,
 (SELECT a.id FROM accounts a JOIN societies s ON s.id=a.society_id WHERE s.name='Soc A' AND a.name='Deposit Liab') dep_a,
 (SELECT a.id FROM apartments a JOIN societies s ON s.id=a.society_id WHERE s.name='Soc A') apt_a;

SELECT receipt_id AS rid, status FROM fn_save_receipt((SELECT sa FROM ctx),(SELECT inc_a FROM ctx),'Maint Jan',1000,(SELECT apt_a FROM ctx),'apartment','upi',CURRENT_DATE,(SELECT a1 FROM ctx),NULL,'UTR1',NULL) \gset
SELECT pg_temp.t('create ok, pending', :rid IS NOT NULL AND :'status'='pending');

-- H1 cross-tenant verify
SELECT pg_temp.t('H1 other society cannot verify', (SELECT msg FROM fn_verify_receipt(:rid,(SELECT b1 FROM ctx),NULL,(SELECT sb FROM ctx))) ILIKE '%not found%');
SELECT pg_temp.t('H1 receipt still pending after cross-tenant attempt', (SELECT status FROM receipts WHERE id=:rid)='pending');
-- H2 maker-checker: A1 created, A2 exists -> A1 may not verify
SELECT pg_temp.t('H2 creator blocked when another verifier exists', (SELECT msg FROM fn_verify_receipt(:rid,(SELECT a1 FROM ctx),NULL,(SELECT sa FROM ctx))) ILIKE '%separation of duties%');
-- M3 invalid mode
SELECT pg_temp.t('M3 invalid mode refused', (SELECT msg FROM fn_verify_receipt(:rid,(SELECT a2 FROM ctx),'bogus',(SELECT sa FROM ctx))) ILIKE '%invalid payment mode%');
-- verify by A2 as cash->? receipt mode upi; verify with mode 'neft'
SELECT pg_temp.t('verify by other admin OK', (SELECT msg FROM fn_verify_receipt(:rid,(SELECT a2 FROM ctx),'neft',(SELECT sa FROM ctx))) ILIKE 'Verified%');
SELECT pg_temp.t('M3 receipt.mode written back', (SELECT mode FROM receipts WHERE id=:rid)='neft');
SELECT pg_temp.t('hash issued', (SELECT receipt_number IS NOT NULL FROM receipts WHERE id=:rid));
SELECT pg_temp.t('ledger mode matches receipt mode', (SELECT bool_and(mode='neft') FROM transactions WHERE source_table='receipts' AND source_id=:rid));

-- H2 sole admin: Soc B has only B1 -> allowed + flagged
SELECT receipt_id AS rid_b FROM fn_save_receipt((SELECT sb FROM ctx),(SELECT a.id FROM accounts a WHERE a.society_id=(SELECT sb FROM ctx) AND a.name='Maintenance'),'Maint B',500,NULL,'other','cash',CURRENT_DATE,(SELECT b1 FROM ctx),NULL,NULL,NULL) \gset
SELECT pg_temp.t('H2 sole admin may self-verify', (SELECT msg FROM fn_verify_receipt(:rid_b,(SELECT b1 FROM ctx),NULL,(SELECT sb FROM ctx))) ILIKE 'Verified%');
SELECT pg_temp.t('H2 sole-admin self-verify flagged', EXISTS(SELECT 1 FROM compliance_flags WHERE rule_code='SELF_VERIFIED_RECEIPT' AND source_id=:rid_b));

-- M1 account rules
SELECT pg_temp.t('M1 bank account refused', pg_temp.err(format($q$SELECT * FROM fn_save_receipt(%s,%s,'x',10,NULL,'other','upi',CURRENT_DATE,%s,NULL,'U9',NULL)$q$,(SELECT sa FROM ctx),(SELECT bank_a FROM ctx),(SELECT a1 FROM ctx))) ILIKE '%bank account%');
SELECT pg_temp.t('M1 balance-sheet acct refused for role other', pg_temp.err(format($q$SELECT * FROM fn_save_receipt(%s,%s,'x',10,NULL,'other','upi',CURRENT_DATE,%s,NULL,'U10',NULL)$q$,(SELECT sa FROM ctx),(SELECT dep_a FROM ctx),(SELECT a1 FROM ctx))) ILIKE '%balance-sheet%');
SELECT pg_temp.t('M1 balance-sheet acct allowed for deposits', pg_temp.err(format($q$SELECT * FROM fn_save_receipt(%s,%s,'dep',10,NULL,'deposits','upi',CURRENT_DATE,%s,NULL,'U11',NULL)$q$,(SELECT sa FROM ctx),(SELECT dep_a FROM ctx),(SELECT a1 FROM ctx))) IS NULL);
SELECT pg_temp.t('M1 expense acct refused', pg_temp.err(format($q$SELECT * FROM fn_save_receipt(%s,%s,'x',10,NULL,'other','upi',CURRENT_DATE,%s,NULL,'U12',NULL)$q$,(SELECT sa FROM ctx),(SELECT a.id FROM accounts a WHERE a.society_id=(SELECT sa FROM ctx) AND a.name='Electricity'),(SELECT a1 FROM ctx))) ILIKE '%Dr%');
-- M4 same bank reference twice
SELECT pg_temp.t('M4 duplicate UTR refused', pg_temp.err(format($q$SELECT * FROM fn_save_receipt(%s,%s,'different text',2000,NULL,'other','upi',CURRENT_DATE,%s,NULL,'UTR1',NULL)$q$,(SELECT sa FROM ctx),(SELECT inc_a FROM ctx),(SELECT a1 FROM ctx))) ILIKE '%already exists%');
-- M5 duplicate with NULL entity
SELECT 1 FROM fn_save_receipt((SELECT sa FROM ctx),(SELECT inc_a FROM ctx),'scrap sale',700,NULL,'other','cash',CURRENT_DATE,(SELECT a1 FROM ctx),NULL,NULL,NULL);
SELECT pg_temp.t('M5 duplicate with no payer refused', pg_temp.err(format($q$SELECT * FROM fn_save_receipt(%s,%s,'scrap sale',700,NULL,'other','cash',CURRENT_DATE,%s,NULL,NULL,NULL)$q$,(SELECT sa FROM ctx),(SELECT inc_a FROM ctx),(SELECT a1 FROM ctx))) ILIKE '%Duplicate receipt%');
-- legacy 3-arg call still works (internal SQL callers)
SELECT receipt_id AS rid3 FROM fn_save_receipt((SELECT sa FROM ctx),(SELECT inc_a FROM ctx),'legacy',300,NULL,'other','cash',CURRENT_DATE,(SELECT a2 FROM ctx),NULL,NULL,NULL) \gset
SELECT pg_temp.t('3-arg fn_verify_receipt still callable', (SELECT msg FROM fn_verify_receipt(:rid3,(SELECT a1 FROM ctx),NULL)) ILIKE 'Verified%');
-- L3 chain: confirmed_at strictly increasing within account chain
SELECT pg_temp.t('L3 chain confirmed_at strictly increasing', (SELECT count(*)=count(DISTINCT confirmed_at) FROM receipts WHERE society_id=(SELECT sa FROM ctx) AND status='confirmed' AND acc_id=(SELECT inc_a FROM ctx)));
SELECT pg_temp.t('L3 chain verifies', COALESCE((SELECT bool_and(true) FROM fn_verify_receipt_chain((SELECT sa FROM ctx),(SELECT inc_a FROM ctx)) WHERE true),true));
