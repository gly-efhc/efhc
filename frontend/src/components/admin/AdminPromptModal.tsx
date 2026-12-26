--- a/frontend/src/components/admin/AdminPromptModal.tsx
+++ b/frontend/src/components/admin/AdminPromptModal.tsx
@@ -9,4 +9,5 @@
   placeholder?: string;
   type?: "text" | "number" | "textarea";
+  readOnly?: boolean;
 };
 
@@ -18,4 +19,5 @@
   values: Record<string, string>;
   busy?: boolean;
+  feedback?: string | null;
   submitDisabled?: boolean;
   onChange: (key: string, value: string) => void;
@@ -49,6 +51,7 @@
                   placeholder={field.placeholder}
                   value={value}
+                  readOnly={field.readOnly}
                   onChange={(e) => {
-                    props.onChange(field.key, e.target.value);
+                    if (!field.readOnly) props.onChange(field.key, e.target.value);
                   }}
                 />
@@ -63,6 +66,7 @@
                   placeholder={field.placeholder}
                   value={value}
+                  readOnly={field.readOnly}
                   onChange={(e) => {
-                    props.onChange(field.key, e.target.value);
+                    if (!field.readOnly) props.onChange(field.key, e.target.value);
                   }}
                 />
@@ -71,4 +75,5 @@
           );
         })}
+        {props.feedback ? <p role="alert" data-admin-feedback="error">{props.feedback}</p> : null}
         <div className="flex gap-2 pt-1">
           <Button variant="secondary" onClick={props.onClose}>
