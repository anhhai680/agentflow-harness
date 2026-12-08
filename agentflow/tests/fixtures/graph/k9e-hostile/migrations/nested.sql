CREATE TABLE deep_one (a INT CHECK ((((((((((((((((((((a > 0)))))))))))))))))))));
CREATE TABLE shallow_one (a INT CHECK (a > 0));
