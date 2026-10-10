-- A chosen workbook can now live in OneDrive or in the source's configured local folder.
ALTER TABLE excel_workbooks ADD COLUMN storage text NOT NULL DEFAULT 'onedrive';
