-- Chuỗi cà phê giả lập "Cà Phê Mây". Tiền tính bằng VND. Dữ liệu bán hàng có đến hôm qua.
--
-- Dữ liệu KHÔNG có (câu hỏi cần những thứ này thì không trả lời được bằng các bảng dưới):
-- - lượt khách, số hoá đơn, thông tin khách hàng (daily_sales chỉ có số sản phẩm bán ra);
-- - chi phí ngoài tiền nhập nguyên liệu: lương, mặt bằng, điện nước... nên không tính được lợi nhuận;
-- - lương, chấm công, đánh giá hay doanh số của TỪNG nhân viên (nhưng vẫn tính được các con số
--   theo cửa hàng, ví dụ doanh thu cửa hàng chia cho số nhân viên của cửa hàng);
-- - dữ liệu bán hàng trước 01/10/2026 và mọi thông tin ngoài công ty.

CREATE TABLE stores (
    id smallint PRIMARY KEY,
    code text UNIQUE NOT NULL,          -- mã cửa hàng: 'LH' Láng Hạ, 'CG' Cầu Giấy, 'HK' Hoàn Kiếm
    name text NOT NULL,                 -- tên đầy đủ, ví dụ 'Cà Phê Mây Láng Hạ'
    district text NOT NULL,             -- quận
    opened_on date NOT NULL             -- ngày khai trương
);

CREATE TABLE staff (
    id integer PRIMARY KEY,
    store_id smallint NOT NULL REFERENCES stores (id),
    full_name text NOT NULL,
    role text NOT NULL,                 -- 'quản lý', 'pha chế', 'thu ngân', 'phục vụ'
    hired_on date NOT NULL              -- ngày vào làm
);

CREATE TABLE products (
    id smallint PRIMARY KEY,
    sku text UNIQUE NOT NULL,
    name text NOT NULL,                 -- tên món, ví dụ 'Bạc xỉu', 'Cold brew', 'Trà đào'
    category text NOT NULL,             -- 'cà phê', 'trà', 'bánh'
    price_vnd integer NOT NULL          -- giá bán một ly / một cái
);

-- Mỗi dòng là MỘT MÓN của một cửa hàng trong một ngày: doanh thu hay số ly của cửa hàng
-- trong một ngày phải SUM qua mọi món.
CREATE TABLE daily_sales (
    store_id smallint NOT NULL REFERENCES stores (id),
    sale_date date NOT NULL,
    product_id smallint NOT NULL REFERENCES products (id),
    quantity integer NOT NULL,          -- số ly / cái bán trong ngày
    revenue_vnd bigint NOT NULL,        -- doanh thu của món đó trong ngày
    PRIMARY KEY (store_id, sale_date, product_id)
);

-- Tồn kho nguyên liệu. 'Trà đào' ở đây là trà đào nguyên liệu (kg), khác món 'Trà đào' trong
-- products: hỏi "còn tồn", "trong kho" là hỏi bảng này.
CREATE TABLE inventory (
    store_id smallint NOT NULL REFERENCES stores (id),
    item text NOT NULL,                 -- nguyên liệu, ví dụ 'Cà phê hạt', 'Sữa tươi'
    unit text NOT NULL,                 -- 'kg', 'lít', 'hộp'
    quantity numeric(10, 2) NOT NULL,   -- tồn kho hiện tại
    updated_on date NOT NULL,
    PRIMARY KEY (store_id, item)
);

CREATE TABLE purchase_orders (
    id integer PRIMARY KEY,
    code text UNIQUE NOT NULL,          -- mã đơn, ví dụ 'PO-1012'
    store_id smallint NOT NULL REFERENCES stores (id),
    item text NOT NULL,                 -- nguyên liệu nhập, cùng tên với inventory.item
    quantity numeric(10, 2) NOT NULL,
    unit text NOT NULL,
    unit_price_vnd integer NOT NULL,    -- giá nhập một đơn vị
    ordered_on date NOT NULL,           -- ngày đặt
    delivery_on date NOT NULL,          -- ngày giao (dự kiến hoặc đã giao)
    status text NOT NULL                -- 'chờ giao', 'đã giao', 'huỷ'
);

CREATE TABLE monthly_targets (
    store_id smallint NOT NULL REFERENCES stores (id),
    month date NOT NULL,                -- ngày 1 của tháng, ví dụ '2026-11-01'
    revenue_target_vnd bigint NOT NULL, -- chỉ tiêu doanh thu cả tháng
    PRIMARY KEY (store_id, month)
);
