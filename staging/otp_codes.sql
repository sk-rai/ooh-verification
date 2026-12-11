BEGIN;
CREATE TABLE IF NOT EXISTS otp_codes (
    phone_number varchar(20) PRIMARY KEY,
    otp varchar(6) NOT NULL,
    expires_at timestamp NOT NULL,
    attempts integer NOT NULL DEFAULT 0
);
COMMIT;
